"""Run: python test_cancellation.py  (uses a temporary database, not yours)."""
import hashlib, hmac, os, sys, threading, time
from datetime import timedelta
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); os.environ['DEMO_PAYMENTS'] = 'True'
from config import Config
from app import create_app
from app.extensions import db
from app.models.user import User
from app.models.cinema import *
from app.refunds import *
from app.utils import now
from sqlalchemy.exc import IntegrityError
import tempfile
DB = os.path.join(tempfile.gettempdir(), 'cineshift_cancel_test.db')
for f in (DB,):
    if os.path.exists(f): os.remove(f)
class C(Config):
    SQLALCHEMY_DATABASE_URI = 'sqlite:///' + DB; WTF_CSRF_ENABLED = False; MAIL_USERNAME = None
    STRIPE_SECRET_KEY = None; TESTING = False
a = create_app(C)
ok = lambda c, m: print(('PASS ' if c else 'FAIL ') + m) or (c or sys.exit(1))
n = [0]
def client(admin=False):
    n[0] += 1; c = a.test_client()
    c.post('/register', data=dict(name=f'U{n[0]}', email=f'u{n[0]}@x.com', password='password1'))
    if admin:
        with a.app_context(): User.query.filter_by(email=f'u{n[0]}@x.com').first().is_admin = True; db.session.commit()
    return c
with a.app_context():
    m = Movie(title='Film'); t = Theatre(name='T', city='C', layout='classic'); db.session.add_all([m, t]); db.session.flush()
    up = Movie(title='Future Film', overview='Sci-Fi', release_date=now().date() + timedelta(days=10)); db.session.add(up)
    def mkshow(hours): s = Show(movie_id=m.id, theatre_id=t.id, starts=now() + timedelta(hours=hours), audi=2); db.session.add(s); db.session.commit(); return s.id
    S30, S10, S1, S40, S50 = mkshow(30), mkshow(10), mkshow(1.5), mkshow(40), mkshow(50)
    rules = get_rules(); rules.convenience_fee = 30; db.session.commit()
def book(c, show, seats):
    r = c.post(f'/shows/{show}/seats', data={'seat': seats}); assert r.status_code == 302, r.status_code
    with a.app_context(): bid = Booking.query.order_by(Booking.id.desc()).first().id
    r = c.post(f'/bookings/{bid}/pay', data=dict(holder='T', number='4242 4242 4242 4242', expiry='12/30', cvv='123'))
    assert r.status_code == 302; return bid
J = dict(headers={'Accept': 'application/json'})
def cancel(c, bid, **body): return c.post(f'/bookings/{bid}/cancel', json=body, **J)
u1, u2, adm = client(), client(), client(admin=True)
ok(a.test_client().get('/admin/cancellations').status_code in (302, 401), 'anonymous cannot open admin')
ok(u1.get('/admin/cancellations').status_code == 403, 'non-admin gets 403 on admin cancellations')

# --- A: 24h+ => 100%, fee excluded, seats freed
bA = book(u1, S30, ['A1', 'A2'])
with a.app_context(): b = db.session.get(Booking, bA); ok(b.total == 360 and b.fee == 30 and b.paid == 390, 'ticket 360 + fee 30 = paid 390')
q = u1.get(f'/bookings/{bA}/cancel-quote').json
ok(q['allowed'] and q['percent'] == 100 and q['refund'] == '₹360.00' and q['has_fee'], 'quote: 100% refund = 360.00, fee excluded')
r = cancel(u1, bA, expected_refund=q['refund_paise'], reason='plans changed'); ok(r.status_code == 200 and r.json['ok'], 'cancel succeeds')
with a.app_context():
    b = db.session.get(Booking, bA); rf = b.refund
    ok(b.status == 'cancelled' and b.cancelled_by == 'USER' and b.seat_list == 'A1, A2', 'status cancelled, seats remembered')
    ok(rf.refund_paise == 36000 and rf.fee_paise == 3000 and rf.charge_paise == 0, 'refund 36000 paise, fee 3000 kept')
    ok(Seat.query.filter_by(booking_id=bA).count() == 0, 'seats released')
    ok(rf.status == 'PROCESSING' and rf.gateway_ref.startswith('SIM-'), 'simulated gateway accepted: PROCESSING')
    ok([e.status for e in rf.events][:2] == ['PENDING', 'PROCESSING'], 'refund history recorded')
    ok(Notification.query.filter_by(user_id=b.user_id).count() >= 1, 'user notified of cancellation')
# --- duplicate cancel / duplicate refund
r = cancel(u1, bA); ok(r.status_code == 409, 'second cancel rejected')
with a.app_context():
    ok(Refund.query.filter_by(booking_id=bA).count() == 1, 'still exactly one refund')
    try:
        db.session.add(Refund(booking_id=bA, user_id=1, ticket_paise=1, percent=1, refund_paise=1, reason='USER', created=now(), updated=now())); db.session.commit(); dup = False
    except IntegrityError: db.session.rollback(); dup = True
    ok(dup, 'database refuses a second refund row for the same booking')
# --- F: freed seat bookable by someone else
b2 = book(u2, S30, ['A1']); ok(True, 'cancelled seat A1 booked again by another user')
# --- G: other user cannot cancel / see
ok(u1.post(f'/bookings/{b2}/cancel', json={}, **J).status_code == 404, "cannot cancel someone else's booking")
# --- B: 2-24h => 75%
bB = book(u1, S10, ['B1']); q = u1.get(f'/bookings/{bB}/cancel-quote').json
ok(q['percent'] == 75 and q['refund'] == '₹135.00' and q['charge'] == '₹45.00', '75% tier: refund 135.00, charge 45.00')
# --- D: tampered expected amount
r = cancel(u1, bB, expected_refund=99999); ok(r.status_code == 409 and r.json['quote']['refund_paise'] == 13500, 'tampered refund amount rejected with fresh quote')
with a.app_context(): ok(db.session.get(Booking, bB).status == 'confirmed', 'booking unchanged after rejected attempt')
r = cancel(u1, bB, expected_refund=13500); ok(r.status_code == 200, '75% cancellation accepted')
with a.app_context(): ok(db.session.get(Booking, bB).refund.refund_paise == 13500, 'refund stored 13500 paise')
# --- C: <2h
bC = book(u1, S1, ['C1']); q = u1.get(f'/bookings/{bC}/cancel-quote').json
ok(not q['allowed'], 'under 2h: quote says not allowed')
r = cancel(u1, bC, expected_refund=0); ok(r.status_code == 409, 'under 2h: direct API call blocked by server')
r = u1.post(f'/bookings/{bC}/cancel', data={}); ok(r.status_code == 302, 'form post also handled')
with a.app_context(): ok(db.session.get(Booking, bC).status == 'confirmed' and db.session.get(Booking, bC).refund is None, 'under 2h: still confirmed, no refund')
# --- H: exact boundaries
with a.app_context():
    b = db.session.get(Booking, bC); st = b.show.starts; R = get_rules()
    ok(quote(b, R, st - timedelta(hours=24))['percent'] == 100, 'exactly 24h before: 100%')
    ok(quote(b, R, st - timedelta(hours=24) + timedelta(seconds=1))['percent'] == 75, '23h59m59s before: 75%')
    ok(quote(b, R, st - timedelta(hours=2))['allowed'], 'exactly 2h before: allowed')
    ok(not quote(b, R, st - timedelta(hours=2) + timedelta(seconds=1))['allowed'], '1h59m59s before: blocked')
    ok(not quote(b, R, st + timedelta(minutes=1))['allowed'], 'after start: blocked')
# --- I: refund lifecycle to COMPLETED, no duplicate notification
with a.app_context():
    Refund.query.update({'updated': now() - timedelta(minutes=3)}); db.session.commit()
    advance_refunds(); advance_refunds()
    rf = db.session.get(Booking, bA).refund; ok(rf.status == 'COMPLETED' and rf.completed_at, 'refund PROCESSING -> COMPLETED')
    ok(Notification.query.filter_by(title='Refund completed', user_id=rf.user_id).count() == 2, 'one completion notice per refund (no duplicates)')
# --- J: failure, auto retry, admin retry
with a.app_context(): get_rules().simulate_failure = True; db.session.commit()
bJ = book(u1, S40, ['D1']); cancel(u1, bJ)
with a.app_context():
    rf = db.session.get(Booking, bJ).refund; ok(rf.status == 'FAILED' and rf.attempts == 1 and 'Simulated' in rf.error, 'gateway error -> FAILED with message')
    ok(Notification.query.filter_by(title='Refund failed').count() == 1, 'failure notification sent')
    Refund.query.filter_by(id=rf.id).update({'updated': now() - timedelta(minutes=3)}); db.session.commit(); advance_refunds()
    ok(db.session.get(Refund, rf.id).attempts == 2, 'automatic retry after delay')
    get_rules().simulate_failure = False; db.session.commit(); rid = rf.id
r = adm.post(f'/admin/refunds/{rid}/retry'); ok(r.status_code == 302, 'admin retry endpoint')
with a.app_context(): ok(db.session.get(Refund, rid).status == 'PROCESSING', 'retry succeeded -> PROCESSING')
# --- K: cinema cancels show
bk1 = book(u1, S50, ['E1', 'E2']); bk2 = book(u2, S50, ['F1'])
u3 = client(); u3.post(f'/shows/{S50}/seats', data={'seat': ['G1']})   # pending hold
r = adm.post(f'/admin/shows/{S50}/cancel', data={'reason': 'Projector failure'}); ok(r.status_code == 302, 'admin cancels show')
with a.app_context():
    for bid, paid in ((bk1, 530), (bk2, 380)):
        b = db.session.get(Booking, bid); ok(b.status == 'cancelled' and b.cancelled_by == 'CINEMA' and b.refund.refund_paise == paid * 100 and b.refund.percent == 100, f'cinema cancel: booking {bid} full refund incl. fee ({paid})')
    ok(Seat.query.filter_by(show_id=S50).count() == 0, 'all seats of cancelled show released (incl. unpaid hold)')
    ok(db.session.get(Show, S50).cancelled, 'show marked cancelled')
ok(u1.get(f'/shows/{S50}/seats').status_code == 404, 'cancelled show cannot be booked')
ok(f'/shows/{S50}/seats' not in u1.get('/movies/1').text, 'cancelled show hidden from movie page')
r = adm.post(f'/admin/shows/{S50}/cancel', data={'reason': 'again'}, follow_redirects=True); ok('already cancelled' in r.text, 'show cannot be cancelled twice')
# --- L: admin rules
r = adm.post('/admin/cancellations/rules', data=dict(cutoff_hours=30, full_refund_hours=24, full_percent=100, partial_percent=75, convenience_fee=0, cancellation_enabled='on'), follow_redirects=True); ok('Invalid rules' in r.text, 'invalid rules rejected')
r = adm.post('/admin/cancellations/rules', data=dict(cutoff_hours=12, full_refund_hours=48, full_percent=90, partial_percent=50, convenience_fee=30, cancellation_enabled='on')); ok(r.status_code == 302, 'valid rules saved')
with a.app_context():
    b = db.session.get(Booking, bB); b2o = Booking.query.filter_by(id=b2).first(); q = quote(b2o)
    ok(quote(b2o)['percent'] == 50 and quote(b2o)['allowed'], 'new rules: 30h before with 48h full window => 50%')
    R = get_rules(); R.cancellation_enabled = False; db.session.commit(); ok(not quote(b2o)['allowed'], 'master switch disables cancellations')
    R.cancellation_enabled = True; R.cutoff_hours, R.full_refund_hours, R.full_percent, R.partial_percent = 2, 24, 100, 75; db.session.commit()
# --- M: pages and upcoming movies
for u in ('/', '/movies', '/movies/1', '/bookings', '/notifications', '/theatres'): ok(u1.get(u).status_code == 200, f'page {u}')
ok('Upcoming Movies' in u1.get('/').text and 'Future Film' in u1.get('/movies').text, 'upcoming movies listed')
with a.app_context(): up_id = Movie.query.filter_by(title='Future Film').first().id
ok('Coming soon' in u1.get(f'/movies/{up_id}').text, 'upcoming movie page banner')
ok(adm.get('/admin/cancellations').status_code == 200 and adm.get('/admin/cancellations?status=FAILED').status_code == 200, 'admin page + filter')
t = u1.get('/bookings').text; ok('Cancellation &amp; refund history' in t and 'Refund timeline' in t and 'REFUND COMPLETED' in t, 'history, timeline, refund status shown')
ok(u1.get(f'/bookings/{bA}/refund-status').json['status'] == 'COMPLETED', 'refund-status API')
# --- N: Stripe path (mocked)
with a.app_context(): get_rules().convenience_fee = 30; db.session.commit()
bN = book(u1, S30, ['H1'])
with a.app_context(): Booking.query.filter_by(id=bN).update({'stripe_session': 'cs_test_1'}); db.session.commit()
sess = mock.Mock(payment_status='paid', payment_intent='pi_1')
with mock.patch('stripe.checkout.Session.retrieve', return_value=sess), mock.patch('stripe.Refund.list', return_value=mock.Mock(data=[])), \
     mock.patch('stripe.Refund.create', return_value=mock.Mock(status='succeeded', id='re_1')) as cr:
    r = cancel(u1, bN); ok(r.status_code == 200, 'stripe cancel ok')
    ok(cr.call_args.kwargs['amount'] == 50000 and cr.call_args.kwargs['payment_intent'] == 'pi_1' and 'idempotency_key' in cr.call_args.kwargs, 'stripe refund amount 50000 paise (500 recliner, 100%) with idempotency key')
with a.app_context(): rf = db.session.get(Booking, bN).refund; ok(rf.status == 'COMPLETED' and rf.gateway_ref == 're_1', 'stripe refund completed')
bN2 = book(u1, S10, ['H2'])
with a.app_context(): Booking.query.filter_by(id=bN2).update({'stripe_session': 'cs_test_2'}); db.session.commit()
with mock.patch('stripe.checkout.Session.retrieve', return_value=sess), mock.patch('stripe.Refund.list', return_value=mock.Mock(data=[])), \
     mock.patch('stripe.Refund.create', side_effect=Exception('card_declined')):
    cancel(u1, bN2)
with a.app_context(): rf = db.session.get(Booking, bN2).refund; ok(rf.status == 'FAILED' and 'card_declined' in rf.error and db.session.get(Booking, bN2).status == 'cancelled', 'stripe error -> refund FAILED, booking stays cancelled')
# --- N2: Razorpay checkout, signature verification, and refund (mocked)
a.config['RAZORPAY_KEY_ID'] = 'rzp_test_id'; a.config['RAZORPAY_KEY_SECRET'] = 'test-secret'
with mock.patch.dict(os.environ, {'DEMO_PAYMENTS': 'False'}), \
     mock.patch('app.razorpay.create_order', return_value={'id': 'order_test_1'}) as create_order:
    r = u1.post(f'/shows/{S30}/seats', data={'seat': 'H4'})
    ok(r.status_code == 302 and '/checkout' in r.location, 'Razorpay order starts hosted checkout')
    with a.app_context():
        bR = Booking.query.order_by(Booking.id.desc()).first()
        razorpay_booking_id = bR.id
        ok(bR.razorpay_order_id == 'order_test_1' and create_order.call_args.args[0] == bR.paid * 100,
           'Razorpay order uses the full booking amount in paise')
    checkout = u1.get(r.location)
    ok(checkout.status_code == 200 and b'checkout.razorpay.com' in checkout.data,
       'Razorpay Checkout page renders')
    order_id, payment_id = 'order_test_1', 'pay_test_1'
    signature = hmac.new(b'test-secret', f'{order_id}|{payment_id}'.encode(), hashlib.sha256).hexdigest()
    invalid = u1.post(f'/bookings/{razorpay_booking_id}/razorpay/verify', data={
        'razorpay_payment_id': payment_id, 'razorpay_order_id': order_id,
        'razorpay_signature': 'invalid',
    })
    ok(invalid.status_code == 302, 'invalid Razorpay signature rejected')
    with a.app_context():
        ok(db.session.get(Booking, razorpay_booking_id).status == 'pending',
           'invalid signature cannot confirm booking')
    with mock.patch('app.razorpay.verified_payment',
                    return_value={'id': payment_id, 'status': 'captured'}):
        verified = u1.post(f'/bookings/{razorpay_booking_id}/razorpay/verify', data={
            'razorpay_payment_id': payment_id, 'razorpay_order_id': order_id,
            'razorpay_signature': signature,
        })
    ok(verified.status_code == 302 and '/ticket' in verified.location,
       'captured Razorpay payment confirms booking')
    with mock.patch('app.razorpay.verified_payment',
                    return_value={'id': payment_id, 'status': 'captured'}), \
         mock.patch('app.razorpay.refund_payment') as duplicate_refund:
        repeated = u1.post(f'/bookings/{razorpay_booking_id}/razorpay/verify', data={
            'razorpay_payment_id': payment_id, 'razorpay_order_id': order_id,
            'razorpay_signature': signature,
        })
    ok(repeated.status_code == 302 and '/ticket' in repeated.location and not duplicate_refund.called,
       'replayed successful callback is idempotent and does not issue another refund')
    with a.app_context():
        razorpay_booking = db.session.get(Booking, razorpay_booking_id)
        ok(razorpay_booking.status == 'confirmed' and razorpay_booking.razorpay_payment_id == payment_id,
           'confirmed booking records the Razorpay payment')
        expected_refund = razorpay_booking.total * 100
    with mock.patch('app.razorpay.refund_payment',
                    return_value={'id': 'rf_test_1', 'status': 'processed'}) as razorpay_refund:
        cancelled = cancel(u1, razorpay_booking_id)
    ok(cancelled.status_code == 200 and razorpay_refund.call_args.args[1] == expected_refund,
       'Razorpay cancellation requests the server-calculated refund in paise')
    with a.app_context():
        refund = db.session.get(Booking, razorpay_booking_id).refund
        ok(refund.status == 'COMPLETED' and refund.gateway_ref == 'rf_test_1',
           'processed Razorpay refund is recorded as completed')
# --- O: concurrency
bO = book(u1, S30, ['H3']); res = []
def go():
    with a.app_context():
        try: cancel_booking(bO, 'USER'); res.append('ok')
        except CancelError: res.append('blocked')
        except Exception as e: res.append('err')
th = [threading.Thread(target=go) for _ in range(4)]; [x.start() for x in th]; [x.join() for x in th]
with a.app_context(): ok(res.count('ok') == 1 and Refund.query.filter_by(booking_id=bO).count() == 1, f'4 simultaneous cancels -> exactly one refund {res}')
# --- P: TMDB imports only a unique exact title automatically
a.config['TMDB_API_KEY'] = 'test-key'
def tmdb_response(results):
    response = mock.Mock()
    response.json.return_value = {'results': results}
    return response
exact = dict(title='Exact Film', overview='A test film', release_date='2027-01-02', poster_path='/poster.jpg')
with mock.patch('app.routes.admin.requests.get', return_value=tmdb_response([exact])):
    r = adm.post('/admin/tmdb/import', data={'tmdb': ' Exact Film '})
ok(r.status_code == 302, 'unique exact TMDB title imports automatically')
with a.app_context():
    imported = Movie.query.filter_by(title='Exact Film').one()
    ok(imported.overview == 'A test film' and imported.poster == 'https://image.tmdb.org/t/p/w500/poster.jpg'
       and str(imported.release_date) == '2027-01-02', 'TMDB metadata and poster saved')
with mock.patch('app.routes.admin.requests.get', return_value=tmdb_response([exact])):
    r = adm.post('/admin/tmdb/import', data={'tmdb': 'Exact Film'})
with a.app_context():
    ok(r.status_code == 302 and Movie.query.filter_by(title='Exact Film').count() == 1,
       'repeated exact search does not create duplicates')
with mock.patch('app.routes.admin.requests.get', return_value=tmdb_response([dict(title='Exact Film: Part II')])):
    r = adm.post('/admin/tmdb/import', data={'tmdb': 'Exact Film: Part II Extra'})
ok(r.status_code == 200 and b'No exact title match found' in r.data,
   'non-exact TMDB result is not imported automatically')
with mock.patch('app.routes.admin.requests.get', return_value=tmdb_response([exact, dict(title='Exact Film')])):
    r = adm.post('/admin/tmdb/import', data={'tmdb': 'Exact Film'})
ok(r.status_code == 200 and b'Multiple exact title matches found' in r.data,
   'ambiguous exact matches require manual selection')
print('ALL TESTS PASSED')
