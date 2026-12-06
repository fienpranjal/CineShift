import os
import re
import time
import stripe
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, current_app, jsonify
from flask_login import login_required, current_user
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models.cinema import Show, Booking, Seat, Waitlist, Notification
from app import razorpay
from app.seat_layout import get_layout, seat_info, total_price
from app.refunds import CancelError, advance_refunds, cancel_booking, get_rules, iso, money, quote, quote_json
from app.ticket import barcode_svg, ticket_number
from app.utils import now, release_expired, notify_waitlist, taken_seats

bp = Blueprint('booking', __name__)


def demo():
    """Demo gateway if switched on, or when running locally without real gateway credentials."""
    if os.environ.get('DEMO_PAYMENTS') == 'True':
        return True
    razorpay_configured = (current_app.config.get('RAZORPAY_KEY_ID')
                           and current_app.config.get('RAZORPAY_KEY_SECRET'))
    stripe_key = current_app.config.get('STRIPE_SECRET_KEY') or ''
    stripe_configured = stripe_key.startswith(('sk_', 'rk_'))
    return not (razorpay_configured or stripe_configured) and not os.environ.get('RENDER')


def payment_gateway():
    if os.environ.get('DEMO_PAYMENTS') == 'True':
        return 'demo'
    if current_app.config.get('RAZORPAY_KEY_ID') and current_app.config.get('RAZORPAY_KEY_SECRET'):
        return 'razorpay'
    key = current_app.config.get('STRIPE_SECRET_KEY') or ''
    if key.startswith(('sk_', 'rk_')):
        return 'stripe'
    return 'demo' if demo() else None


def confirm(b):
    """pending -> confirmed as one atomic step, so a repeated payment cannot confirm twice."""
    changed = Booking.query.filter(Booking.id == b.id, Booking.status == 'pending').update(
        {'status': 'confirmed'}, synchronize_session=False)
    db.session.commit()
    return bool(changed)


def wants_json():
    return request.is_json or request.accept_mimetypes.best == 'application/json'


def own(booking_id):
    b = db.get_or_404(Booking, booking_id)
    if b.user_id != current_user.id:
        abort(404)
    return b


def upcoming(show_id):
    s = db.get_or_404(Show, show_id)
    if s.starts <= now() or s.cancelled:
        abort(404)
    return s


def matrix(show, **extra):
    taken = taken_seats(show.id)
    layout = show.theatre.layout
    return render_template('seats.html', show=show, tiers=get_layout(layout), taken=taken,
                           full=len(taken) >= len(seat_info(layout)), **extra)


def free_count(show):
    return len(seat_info(show.theatre.layout)) - len(taken_seats(show.id))


@bp.route('/shows/<int:show_id>/seats', methods=['GET', 'POST'])
@login_required
def seats(show_id):
    release_expired()
    show = upcoming(show_id)
    if request.method == 'GET':
        return matrix(show)
    chosen = request.form.getlist('seat')
    try:
        total = total_price(chosen, show.theatre.layout)
    except ValueError as e:
        flash(str(e))
        return redirect(request.path)
    gateway = payment_gateway()
    if gateway is None:
        flash('Online payment is not set up yet.')
        return redirect(request.path)
    b = Booking(user_id=current_user.id, show_id=show.id, total=total, fee=get_rules().convenience_fee, created=now(),
                seats=[Seat(show_id=show.id, code=c) for c in chosen])
    db.session.add(b)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('One of those seats was just taken.')
        return redirect(request.path)
    if gateway == 'demo':
        return redirect(url_for('booking.pay', booking_id=b.id))
    if gateway == 'razorpay':
        try:
            order = razorpay.create_order(b.paid * 100, b.id)
            b.razorpay_order_id = order['id']
            db.session.commit()
        except Exception:
            current_app.logger.exception('Razorpay order creation failed')
            db.session.rollback()
            db.session.delete(db.session.get(Booking, b.id))
            db.session.commit()
            flash('Payment could not be started. Try again.')
            return redirect(request.path)
        return redirect(url_for('booking.razorpay_checkout', booking_id=b.id))
    base = current_app.config['BASE_URL'].rstrip('/')
    key = current_app.config['STRIPE_SECRET_KEY']
    try:
        stripe.api_key = key
        cs = stripe.checkout.Session.create(
            mode='payment', expires_at=int(time.time()) + 31 * 60,
            customer_email=current_user.email,
            line_items=[{'quantity': 1, 'price_data': {'currency': 'inr', 'unit_amount': total * 100,
                         'product_data': {'name': f"{show.movie.title}: {', '.join(chosen)}"}}}]
                       + ([{'quantity': 1, 'price_data': {'currency': 'inr', 'unit_amount': b.fee * 100,
                            'product_data': {'name': 'Convenience fee (non-refundable)'}}}] if b.fee else []),
            success_url=base + url_for('booking.success', booking_id=b.id),
            cancel_url=base + url_for('booking.mine'))
    except Exception:
        current_app.logger.exception('Stripe error')
        db.session.delete(b)
        db.session.commit()
        flash('Payment could not be started. Try again.')
        return redirect(request.path)
    b.stripe_session = cs.id
    db.session.commit()
    return redirect(cs.url, code=303)


@bp.get('/bookings/<int:booking_id>/checkout')
@login_required
def razorpay_checkout(booking_id):
    release_expired()
    b = own(booking_id)
    if (b.status != 'pending' or not b.razorpay_order_id or b.show.starts <= now()
            or payment_gateway() != 'razorpay'):
        flash('This booking is not awaiting payment.')
        return redirect(url_for('booking.mine'))
    return render_template('pay.html', b=b, razorpay_key_id=current_app.config['RAZORPAY_KEY_ID'],
                           razorpay_checkout=True)


@bp.post('/bookings/<int:booking_id>/razorpay/verify')
@login_required
def razorpay_verify(booking_id):
    b = own(booking_id)
    payment_id = request.form.get('razorpay_payment_id', '')
    order_id = request.form.get('razorpay_order_id', '')
    signature = request.form.get('razorpay_signature', '')
    if (not b.razorpay_order_id or order_id != b.razorpay_order_id
            or not razorpay.verify_signature(order_id, payment_id, signature)):
        flash('Payment verification failed. Please try again or contact support.')
        return redirect(url_for('booking.razorpay_checkout', booking_id=b.id)
                        if b.status == 'pending' else url_for('booking.mine'))
    try:
        payment = razorpay.verified_payment(payment_id, order_id, b.paid * 100)
        if b.status != 'pending':
            if b.razorpay_payment_id == payment['id']:
                if b.status == 'confirmed':
                    return redirect(url_for('booking.ticket', booking_id=b.id))
                return redirect(url_for('booking.mine'))
            if b.status == 'expired':
                try:
                    razorpay.refund_payment(payment_id, b.paid * 100, f'late-booking-{b.id}')
                    flash('The seat hold expired, so the captured payment is being refunded.')
                except Exception:
                    current_app.logger.exception('Could not refund late Razorpay payment for booking %s', b.id)
                    flash('Payment was captured after the seat hold expired. Contact support to arrange a refund.')
            else:
                flash('Payment was captured, but this booking is no longer active. Contact support.')
            return redirect(url_for('booking.mine'))
        changed = Booking.query.filter(
            Booking.id == b.id, Booking.status == 'pending',
            Booking.razorpay_order_id == order_id,
        ).update({'status': 'confirmed', 'razorpay_payment_id': payment['id']},
                 synchronize_session=False)
        db.session.commit()
        if not changed:
            db.session.refresh(b)
            if b.status == 'confirmed' and b.razorpay_payment_id == payment['id']:
                return redirect(url_for('booking.ticket', booking_id=b.id))
            if b.status == 'expired':
                try:
                    razorpay.refund_payment(payment_id, b.paid * 100, f'late-booking-{b.id}')
                    flash('The seat hold expired, so the captured payment is being refunded.')
                except Exception:
                    current_app.logger.exception('Could not refund late Razorpay payment for booking %s', b.id)
                    flash('Payment was captured after the seat hold expired. Contact support to arrange a refund.')
                return redirect(url_for('booking.mine'))
            flash('Payment was captured, but this booking is no longer active. Contact support.')
            return redirect(url_for('booking.mine'))
        flash('Payment received. Booking confirmed.')
        return redirect(url_for('booking.ticket', booking_id=b.id))
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Razorpay payment verification failed for booking %s', b.id)
        flash('We could not verify the payment right now. Check My Bookings before trying again.')
        return redirect(url_for('booking.mine'))


TEST_CARD = '4242424242424242'


@bp.route('/bookings/<int:booking_id>/pay', methods=['GET', 'POST'])
@login_required
def pay(booking_id):
    """Demo gateway: accepts only the test card. Card details are never saved."""
    if not demo():
        abort(404)
    release_expired()
    b = own(booking_id)
    if b.status != 'pending' or b.stripe_session or b.razorpay_order_id or b.show.starts <= now():
        flash('This booking is not awaiting payment.')
        return redirect(url_for('booking.mine'))
    if request.method == 'POST':
        number = request.form.get('number', '').replace(' ', '')
        expiry = re.fullmatch(r'(0[1-9]|1[0-2])/(\d{2})', request.form.get('expiry', '').strip())
        today = now()
        if number != TEST_CARD:
            flash('Demo only: use the test card 4242 4242 4242 4242. Never enter a real card.')
        elif not expiry or (2000 + int(expiry[2]), int(expiry[1])) < (today.year, today.month):
            flash('Enter a future expiry date as MM/YY.')
        elif not re.fullmatch(r'\d{3}', request.form.get('cvv', '')):
            flash('CVV must be 3 digits (any number for the demo).')
        elif not request.form.get('holder', '').strip():
            flash('Enter a name.')
        else:
            if confirm(b):
                flash('Demo payment successful. No money was charged.')
            else:
                flash('This booking was already paid or released.')
            return redirect(url_for('booking.ticket', booking_id=b.id))
    return render_template('pay.html', b=b)


@bp.route('/bookings/<int:booking_id>/success')
@login_required
def success(booking_id):
    b = own(booking_id)
    if b.status == 'pending' and b.stripe_session:
        stripe.api_key = current_app.config['STRIPE_SECRET_KEY']
        if stripe.checkout.Session.retrieve(b.stripe_session).payment_status == 'paid':
            if confirm(b):
                flash('Payment received. Booking confirmed.')
        else:
            flash('Payment was not completed. Your seats are held for a few minutes; try again from My Bookings.')
    db.session.refresh(b)
    if b.status == 'confirmed':
        return redirect(url_for('booking.ticket', booking_id=b.id))
    return redirect(url_for('booking.mine'))


@bp.route('/bookings/<int:booking_id>/ticket')
@login_required
def ticket(booking_id):
    b = own(booking_id)
    if b.status != 'confirmed':
        flash('A ticket is available only for confirmed bookings.')
        return redirect(url_for('booking.mine'))
    info = seat_info(b.show.theatre.layout)
    lines = sorted(((s.code, *info[s.code]) for s in b.seats), key=lambda x: (x[0][0], int(x[0][1:])))
    number = ticket_number(b)
    return render_template('ticket.html', b=b, lines=lines, number=number, barcode=barcode_svg(number))


@bp.route('/bookings')
@login_required
def mine():
    release_expired()
    advance_refunds()
    rows = Booking.query.filter_by(user_id=current_user.id).order_by(Booking.id.desc()).all()
    rules = get_rules()
    quotes = {b.id: quote(b, rules) for b in rows if b.status == 'confirmed' and b.show.starts > now()}
    return render_template('bookings.html', bookings=rows, now=now(), quotes=quotes, rules=rules, server_now=iso(now()))


@bp.get('/bookings/<int:booking_id>/cancel-quote')
@login_required
def cancel_quote(booking_id):
    """JSON: ticket details, cancellation charge and refund shown in the confirmation popup."""
    b = own(booking_id)
    return jsonify(quote_json(b, quote(b)))


@bp.post('/bookings/<int:booking_id>/cancel')
@login_required
def cancel(booking_id):
    """Cancel a booking. Rules and the refund amount are decided here; nothing is trusted from the browser."""
    b = own(booking_id)
    data = request.get_json(silent=True) or request.form
    expected = data.get('expected_refund')
    try:
        refund = cancel_booking(b.id, by='USER', reason=data.get('reason', ''),
                                expected_paise=int(expected) if str(expected or '').isdigit() else None)
    except CancelError as e:
        if wants_json():
            body = {'ok': False, 'message': e.message}
            if e.quote:
                body['quote'] = quote_json(b, e.quote)
            return jsonify(body), 409
        flash(e.message)
        return redirect(url_for('booking.mine'))
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Cancellation failed')
        if wants_json():
            return jsonify({'ok': False, 'message': 'Something went wrong. Nothing was changed; please try again.'}), 500
        flash('Something went wrong. Nothing was changed; please try again.')
        return redirect(url_for('booking.mine'))
    msg = f'Booking cancelled. Refund of {money(refund.refund_paise)} started.'
    flash(msg)
    if wants_json():
        return jsonify({'ok': True, 'message': msg, 'refund_status': refund.status})
    return redirect(url_for('booking.mine'))


@bp.get('/bookings/<int:booking_id>/refund-status')
@login_required
def refund_status(booking_id):
    b = own(booking_id)
    advance_refunds()
    r = b.refund
    if not r:
        return jsonify({'status': None})
    return jsonify({'status': r.status, 'refund_paise': r.refund_paise, 'attempts': r.attempts,
                    'events': [{'status': e.status, 'note': e.note, 'at': e.created.isoformat()} for e in r.events]})


@bp.route('/notifications')
@login_required
def notifications():
    items = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.id.desc()).limit(100).all()
    unread = [n.id for n in items if not n.is_read]
    html = render_template('notifications.html', items=items)
    if unread:
        Notification.query.filter(Notification.id.in_(unread)).update({'is_read': True}, synchronize_session=False)
        db.session.commit()
    return html


@bp.route('/bookings/<int:booking_id>/reschedule', methods=['GET', 'POST'])
@login_required
def reschedule(booking_id):
    release_expired()
    b = own(booking_id)
    if b.status != 'confirmed' or b.show.starts <= now():
        abort(404)
    options = Show.query.filter(Show.movie_id == b.show.movie_id, Show.id != b.show_id,
                                Show.theatre_id == b.show.theatre_id, Show.cancelled.is_(False),
                                Show.starts > now()).order_by(Show.starts).all()
    target = request.args.get('show', type=int)
    if not target:
        free = {s.id: free_count(s) for s in options}
        return render_template('reschedule.html', b=b, options=options, free=free)
    show = next((s for s in options if s.id == target), None) or abort(404)
    if free_count(show) < len(b.seats):
        flash('That slot does not have enough free seats.')
        return redirect(url_for('booking.reschedule', booking_id=b.id))
    if request.method == 'GET':
        return matrix(show, moving=b)
    chosen = request.form.getlist('seat')
    try:
        if total_price(chosen, show.theatre.layout) != b.total or len(chosen) != len(b.seats):
            raise ValueError(f'Pick {len(b.seats)} seats totalling ₹{b.total}.')
        old = b.show_id
        b.seats = [Seat(show_id=show.id, code=c) for c in chosen]
        b.show = show
        db.session.commit()
    except ValueError as e:
        flash(str(e))
        return redirect(request.full_path)
    except IntegrityError:
        db.session.rollback()
        flash('One of those seats was just taken.')
        return redirect(request.full_path)
    notify_waitlist(old)
    flash('Booking rescheduled. Here is your new ticket.')
    return redirect(url_for('booking.ticket', booking_id=b.id))


@bp.post('/shows/<int:show_id>/waitlist')
@login_required
def waitlist(show_id):
    upcoming(show_id)
    if not Waitlist.query.filter_by(show_id=show_id, user_id=current_user.id).first():
        db.session.add(Waitlist(show_id=show_id, user_id=current_user.id))
        db.session.commit()
    flash('You are on the waitlist.')
    return redirect(url_for('booking.seats', show_id=show_id))
