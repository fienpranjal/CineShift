from datetime import datetime, timedelta, timezone
import stripe
from flask import current_app, url_for
from flask_mail import Message
from app.extensions import db, mail
from app.models.cinema import Booking, Seat, Waitlist, Show
from app import razorpay

HOLD = timedelta(minutes=35)  # longer than the Stripe checkout expiry (31 min)


def now():
    """Current India time, matching the show times typed by the admin."""
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).replace(tzinfo=None)


def notify_waitlist(show_id):
    if not current_app.config.get('MAIL_USERNAME'):
        return
    show = db.session.get(Show, show_id)
    link = current_app.config['BASE_URL'].rstrip('/') + url_for('booking.seats', show_id=show_id)
    for w in Waitlist.query.filter_by(show_id=show_id).all():
        try:
            mail.send(Message(f'Seats available: {show.movie.title}', recipients=[w.user.email],
                              body=f'Seats just opened up. Book here: {link}'))
            db.session.delete(w)
            db.session.commit()
        except Exception:
            current_app.logger.exception('Waitlist email failed')


def release_expired():
    """Free unpaid holds. A hold that was actually paid is confirmed instead."""
    old = Booking.query.filter(Booking.status == 'pending', Booking.created < now() - HOLD).all()
    freed = set()
    for b in old:
        if b.razorpay_order_id:
            try:
                payment = razorpay.captured_order_payment(b.razorpay_order_id, b.paid * 100)
                if payment:
                    b.status = 'confirmed'
                    b.razorpay_payment_id = payment['id']
                    continue
            except Exception:
                current_app.logger.exception('Could not check Razorpay payment; keeping hold')
                continue
        elif b.stripe_session:
            try:
                stripe.api_key = current_app.config['STRIPE_SECRET_KEY']
                if stripe.checkout.Session.retrieve(b.stripe_session).payment_status == 'paid':
                    b.status = 'confirmed'
                    continue
            except Exception:
                current_app.logger.exception('Could not check payment; keeping hold')
                continue
        b.status = 'expired'
        b.seats.clear()
        freed.add(b.show_id)
    db.session.commit()
    for show_id in freed:
        notify_waitlist(show_id)


def taken_seats(show_id):
    return {s.code for s in Seat.query.filter_by(show_id=show_id)}
