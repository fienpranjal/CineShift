"""Cancellation rules, refund calculation and refund processing.

All money is stored in paise (integers). Every rule is checked here on the server, so changing a
browser request cannot bypass it. A booking can be cancelled only once: the status change is a single
atomic UPDATE (confirmed -> cancelled) and each booking can own only one Refund row (unique key).
"""
import secrets
from datetime import timedelta

import stripe
from flask import current_app
from flask_mail import Message
from sqlalchemy.exc import IntegrityError

from app.extensions import db, mail
from app.models.cinema import (Booking, CancellationRule, Notification, Refund, RefundEvent, Seat,
                               Show, Waitlist)
from app.utils import now, notify_waitlist
from app import razorpay

SETTLE = timedelta(seconds=60)      # simulated gateway settles a refund after this long
RETRY_GAP = timedelta(minutes=2)    # wait before an automatic retry of a failed refund
MAX_AUTO_ATTEMPTS = 3


class CancelError(Exception):
    def __init__(self, message, quote=None):
        super().__init__(message)
        self.message, self.quote = message, quote


def money(paise):
    return f'₹{(paise or 0) / 100:,.2f}'


def iso(dt):
    """Show times are India time; give the browser an explicit offset."""
    return dt.strftime('%Y-%m-%dT%H:%M:%S') + '+05:30'


def get_rules():
    rules = db.session.get(CancellationRule, 1)
    if not rules:
        db.session.add(CancellationRule(id=1, updated=now()))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
        rules = db.session.get(CancellationRule, 1)
    return rules


# ----------------------------------------------------------------------------- quote
def quote(booking, rules=None, at=None):
    """What would happen if this booking were cancelled by the customer right now."""
    rules = rules or get_rules()
    at = at or now()
    start = booking.show.starts
    deadline = start - timedelta(hours=rules.cutoff_hours)
    full_until = start - timedelta(hours=rules.full_refund_hours)
    ticket = booking.total * 100
    fee = booking.fee * 100
    allowed, reason, percent = False, '', 0
    if booking.status != 'confirmed':
        reason = 'Only confirmed bookings can be cancelled.'
    elif booking.show.cancelled:
        reason = 'This show was cancelled by the cinema.'
    elif not rules.cancellation_enabled:
        reason = 'Cancellations are currently switched off.'
    elif start <= at:
        reason = 'The show has already started.'
    elif at > deadline:
        reason = f'Cancellation closed {rules.cutoff_hours} hour(s) before the show.'
    else:
        allowed = True
        percent = rules.full_percent if at <= full_until else rules.partial_percent
    refund = ticket * percent // 100 if allowed else 0
    return {
        'allowed': allowed, 'reason': reason, 'percent': percent,
        'ticket_paise': ticket, 'refund_paise': refund,
        'charge_paise': ticket - refund if allowed else 0, 'fee_paise': fee,
        'deadline': deadline, 'full_until': full_until,
        'summary': (f'Cancellation open until {deadline:%d %b, %I:%M %p}' if allowed else reason),
    }


def quote_json(booking, q):
    """JSON-safe version of a quote for the confirmation dialog (all numbers calculated on the server)."""
    show = booking.show
    return {
        'allowed': q['allowed'], 'reason': q['reason'], 'percent': q['percent'],
        'movie': show.movie.title, 'theatre': f'{show.theatre.name}, {show.theatre.city}',
        'audi': show.audi, 'starts': f'{show.starts:%d %b %Y, %I:%M %p}',
        'seats': ', '.join(sorted(s.code for s in booking.seats)) or booking.seat_list or '-',
        'ticket': money(q['ticket_paise']), 'charge': money(q['charge_paise']),
        'fee': money(q['fee_paise']), 'refund': money(q['refund_paise']),
        'refund_paise': q['refund_paise'], 'has_fee': q['fee_paise'] > 0,
        'deadline': iso(q['deadline']), 'server_now': iso(now()),
    }


# ----------------------------------------------------------------------------- notifications
def notify(user, title, message, email=True):
    db.session.add(Notification(user_id=user.id, title=title, message=message[:500], created=now()))
    db.session.commit()
    if email and current_app.config.get('MAIL_USERNAME'):
        try:
            mail.send(Message(f'CineShift: {title}', recipients=[user.email], body=message))
        except Exception:
            current_app.logger.exception('Notification email failed')


# ----------------------------------------------------------------------------- cancel
def cancel_booking(booking_id, by='USER', reason='', expected_paise=None):
    """Cancel one booking and create its refund, all in one transaction. Raises CancelError."""
    b = db.session.get(Booking, booking_id)
    if not b:
        raise CancelError('Booking not found.')
    at = now()
    q = quote(b, at=at)
    if by == 'USER':
        if not q['allowed']:
            raise CancelError(q['reason'], q)
        if expected_paise is not None and int(expected_paise) != q['refund_paise']:
            raise CancelError('The refund amount has changed. Please review it and confirm again.', q)
        percent, refund_paise, charge, fee_kept = q['percent'], q['refund_paise'], q['charge_paise'], q['fee_paise']
        why = (reason or '').strip()[:200] or 'Cancelled by customer'
    else:  # the cinema cancelled the show: refund everything the customer paid, including the fee
        if b.status != 'confirmed':
            raise CancelError('Only confirmed bookings can be cancelled.')
        percent, refund_paise, charge, fee_kept = 100, b.paid * 100, 0, 0
        why = (reason or 'Show cancelled by cinema')[:200]
    show_id, user = b.show_id, b.user
    codes = ', '.join(sorted(s.code for s in b.seats))[:200]
    movie = b.show.movie.title
    try:
        changed = Booking.query.filter(Booking.id == b.id, Booking.status == 'confirmed').update(
            {'status': 'cancelled', 'cancelled_at': at, 'cancelled_by': by, 'cancel_reason': why,
             'seat_list': codes}, synchronize_session=False)
        if changed != 1:  # someone else cancelled it a moment ago
            db.session.rollback()
            raise CancelError('This booking is already cancelled.')
        Seat.query.filter_by(booking_id=b.id).delete(synchronize_session=False)  # seats are free again
        refund = Refund(booking_id=b.id, user_id=b.user_id, ticket_paise=b.total * 100, fee_paise=fee_kept,
                        percent=percent, charge_paise=charge, refund_paise=refund_paise, reason=by,
                        status='PENDING', created=at, updated=at)
        db.session.add(refund)
        db.session.flush()
        db.session.add(RefundEvent(refund_id=refund.id, status='PENDING', created=at,
                                   note=f'Refund of {money(refund_paise)} requested ({percent}% of ticket price)'))
        db.session.commit()
        refund_id = refund.id
    except IntegrityError:
        db.session.rollback()
        raise CancelError('A refund already exists for this booking.')
    if by == 'USER':
        notify(user, 'Booking cancelled',
               f'Your booking for {movie} (seats {codes}) is cancelled. Refund of {money(refund_paise)} '
               f'({percent}% of the ticket price) has been started.')
        notify_waitlist(show_id)
    else:
        notify(user, 'Show cancelled by cinema',
               f'{movie} was cancelled by the cinema ({why}). A full refund of {money(refund_paise)} has been started.')
    process_refund(refund_id)
    return db.session.get(Refund, refund_id)


def cancel_show(show_id, reason):
    """Cinema cancels a show: every confirmed booking is cancelled with a full refund."""
    show = db.session.get(Show, show_id)
    if not show:
        raise CancelError('Show not found.')
    if show.cancelled:
        raise CancelError('This show is already cancelled.')
    show.cancelled, show.cancel_reason = True, reason[:200]   # new bookings are blocked from now on
    db.session.commit()
    done = failed = 0
    for bid in [b.id for b in Booking.query.filter_by(show_id=show_id, status='confirmed')]:
        try:
            cancel_booking(bid, by='CINEMA', reason=f'Show cancelled by cinema: {reason}')
            done += 1
        except CancelError:
            current_app.logger.exception('Could not cancel booking %s', bid)
            failed += 1
    for b in Booking.query.filter_by(show_id=show_id, status='pending').all():  # unpaid holds
        b.status = 'expired'
        b.seats.clear()
    waiting = Waitlist.query.filter_by(show_id=show_id).all()
    for w in waiting:
        notify(w.user, 'Show cancelled', f'{show.movie.title} at {show.theatre.name} was cancelled.', email=False)
        db.session.delete(w)
    db.session.commit()
    return done, failed


# ----------------------------------------------------------------------------- refund processing
def _transition(refund_id, frm, to, note, **fields):
    """Atomic status change; returns False if the refund was not in the expected state."""
    vals = {'status': to, 'updated': now(), **fields}
    if to == 'COMPLETED':
        vals['completed_at'] = now()
    changed = Refund.query.filter(Refund.id == refund_id, Refund.status == frm).update(vals, synchronize_session=False)
    if not changed:
        db.session.rollback()
        return False
    db.session.add(RefundEvent(refund_id=refund_id, status=to, note=note[:300], created=now()))
    db.session.commit()
    r = db.session.get(Refund, refund_id)
    if to == 'COMPLETED' and r.refund_paise:
        notify(r.user, 'Refund completed', f'Your refund of {money(r.refund_paise)} for '
               f'{r.booking.show.movie.title} has been completed.')
    elif to == 'FAILED':
        notify(r.user, 'Refund failed', f'We could not complete your refund of {money(r.refund_paise)}. '
               'It will be retried automatically; contact support if it stays failed.')
    return True


def process_refund(refund_id):
    """Send a PENDING (or FAILED, when retrying) refund to the gateway. Safe to call twice."""
    changed = Refund.query.filter(Refund.id == refund_id, Refund.status.in_(('PENDING', 'FAILED'))).update(
        {'status': 'PROCESSING', 'attempts': Refund.attempts + 1, 'updated': now(), 'error': None},
        synchronize_session=False)
    if not changed:  # already being handled: no duplicate refund
        db.session.rollback()
        return db.session.get(Refund, refund_id)
    r = db.session.get(Refund, refund_id)
    db.session.add(RefundEvent(refund_id=r.id, status='PROCESSING', created=now(),
                               note=f'Attempt {r.attempts} sent to payment gateway'))
    db.session.commit()
    r = db.session.get(Refund, refund_id)
    try:
        if r.refund_paise == 0:
            _transition(r.id, 'PROCESSING', 'COMPLETED', 'No refund due for this cancellation')
        elif r.booking.stripe_session:
            status, ref = _stripe_refund(r)
            if status == 'COMPLETED':
                _transition(r.id, 'PROCESSING', 'COMPLETED', 'Refund succeeded at Stripe', gateway_ref=ref)
            else:
                Refund.query.filter_by(id=r.id).update({'gateway_ref': ref})
                db.session.commit()
        elif r.booking.razorpay_payment_id:
            result = razorpay.refund_payment(r.booking.razorpay_payment_id, r.refund_paise, r.id)
            status, ref = result.get('status'), result.get('id')
            if status == 'processed':
                _transition(r.id, 'PROCESSING', 'COMPLETED', 'Refund succeeded at Razorpay', gateway_ref=ref)
            elif status == 'pending':
                Refund.query.filter_by(id=r.id).update({'gateway_ref': ref})
                db.session.commit()
            else:
                raise RuntimeError(f'Razorpay refund {status or "failed"}')
        else:
            if get_rules().simulate_failure:
                raise RuntimeError('Simulated gateway error (demo setting)')
            ref = f'SIM-{r.id:06d}-{secrets.token_hex(3).upper()}'
            Refund.query.filter_by(id=r.id).update({'gateway_ref': ref})
            db.session.add(RefundEvent(refund_id=r.id, status='PROCESSING', created=now(),
                                       note='Simulated gateway accepted the refund'))
            db.session.commit()
    except Exception as e:
        current_app.logger.exception('Refund %s failed', refund_id)
        db.session.rollback()
        _transition(refund_id, 'PROCESSING', 'FAILED', f'Gateway error: {e}', error=str(e)[:300])
    return db.session.get(Refund, refund_id)


def _stripe_refund(r):
    """Create (or adopt an existing) Stripe refund. Returns (status, refund id)."""
    stripe.api_key = current_app.config['STRIPE_SECRET_KEY']
    cs = stripe.checkout.Session.retrieve(r.booking.stripe_session)
    if cs.payment_status != 'paid':
        raise RuntimeError('The original payment was not completed, so there is nothing to refund.')
    for old in stripe.Refund.list(payment_intent=cs.payment_intent, limit=100).data:
        if (old.get('metadata') or {}).get('refund_id') == str(r.id):   # an earlier attempt got through
            ref = old
            break
    else:
        ref = stripe.Refund.create(payment_intent=cs.payment_intent, amount=r.refund_paise,
                                   metadata={'refund_id': str(r.id)},
                                   idempotency_key=f'cineshift-refund-{r.id}-{r.attempts}')
    if ref.status in ('failed', 'canceled'):
        raise RuntimeError(f'Stripe refund {ref.status}')
    return ('COMPLETED' if ref.status == 'succeeded' else 'PROCESSING'), ref.id


def advance_refunds():
    """Move refunds along: settle processing ones, send stuck ones, retry failed ones (called on page loads)."""
    t = now()
    for r in Refund.query.filter(Refund.status == 'PROCESSING', Refund.updated < t - SETTLE).all():
        if (r.gateway_ref or '').startswith('SIM-'):
            _transition(r.id, 'PROCESSING', 'COMPLETED', 'Simulated gateway completed the refund')
        elif r.gateway_ref:
            try:
                if r.booking.razorpay_payment_id:
                    status = razorpay.get_refund(r.booking.razorpay_payment_id, r.gateway_ref).get('status')
                    if status == 'processed':
                        _transition(r.id, 'PROCESSING', 'COMPLETED', 'Refund succeeded at Razorpay')
                    elif status == 'failed':
                        _transition(r.id, 'PROCESSING', 'FAILED', 'Razorpay refund failed', error=status)
                else:
                    stripe.api_key = current_app.config['STRIPE_SECRET_KEY']
                    status = stripe.Refund.retrieve(r.gateway_ref).status
                    if status == 'succeeded':
                        _transition(r.id, 'PROCESSING', 'COMPLETED', 'Refund succeeded at Stripe')
                    elif status in ('failed', 'canceled'):
                        _transition(r.id, 'PROCESSING', 'FAILED', f'Stripe refund {status}', error=status)
            except Exception:
                current_app.logger.exception('Could not check refund %s', r.id)
    for r in Refund.query.filter(Refund.status == 'PENDING', Refund.updated < t - timedelta(seconds=30)).all():
        process_refund(r.id)
    for r in Refund.query.filter(Refund.status == 'FAILED', Refund.attempts < MAX_AUTO_ATTEMPTS,
                                 Refund.updated < t - RETRY_GAP).all():
        process_refund(r.id)
