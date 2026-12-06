# Cancellation & Refund system: integration guide

## Install over an existing project
1. Back up your project folder and your `instance` folder (database).
2. Copy everything in this zip over your project (replace files). Keep your `.env` and `instance`.
3. `venv\Scripts\python.exe -m pip install -r requirements.txt`
4. `venv\Scripts\python.exe seed.py` then `venv\Scripts\python.exe run.py`

## Database changes (no manual migration needed)
At start-up the app creates the new tables and adds the new columns to old tables automatically
(`upgrade_old_database` in `app/__init__.py`, tested on a database from the previous version).
- New tables: `cancellation_rule`, `refund`, `refund_event`, `notification`
- New columns: `booking.fee, cancelled_at, cancelled_by, cancel_reason, seat_list`;
  `show.cancelled, cancel_reason`; `movie.release_date`
- If you use Flask-Migrate instead: `flask --app run db migrate -m "cancellation"` then `flask --app run db upgrade`
  (the project had no migrations folder, so this is optional).

## New files / changed files
- New: `app/refunds.py` (all rules and refund logic), `app/static/cancel.js`, templates `notifications.html`,
  `admin_cancellations.html`, `_upcoming.html`, `test_cancellation.py`
- Changed: `models/cinema.py`, `routes/booking.py`, `routes/admin.py`, `routes/main.py`, `bookings.html`, `base.html`,
  `pay.html`, `ticket.html`, `home.html`, `movies.html`, `movie.html`, `seed.py`

## Endpoints
| Method and URL | Purpose |
|---|---|
| GET `/bookings/<id>/cancel-quote` | JSON: details, charge and refund for the popup |
| POST `/bookings/<id>/cancel` | Cancel (JSON body `{expected_refund, reason}` or a form). 409 if blocked |
| GET `/bookings/<id>/refund-status` | JSON: refund status and history |
| GET `/notifications` | User notifications |
| GET `/admin/cancellations` | Admin: rules, refunds, cancel shows |
| POST `/admin/cancellations/rules` | Save rules |
| POST `/admin/refunds/<id>/retry` | Retry a failed refund |
| POST `/admin/shows/<id>/cancel` | Cinema cancels a show: full refunds |

## How it stays safe
- The server recomputes the time window and refund on every request; the browser only sends the amount it showed,
  and a mismatch is refused (409) with a fresh quote.
- Cancelling is one atomic `UPDATE ... WHERE status='confirmed'` plus seat release plus refund row in one transaction.
  `refund.booking_id` is unique, so a booking can never get two refunds. Tested with 4 simultaneous cancels.
- Refund states: PENDING, PROCESSING, COMPLETED, FAILED. Failed refunds retry automatically (3 times, 2 minutes apart)
  and can be retried by the admin. Stripe refunds use an idempotency key and check for an existing refund first.
- Without a Stripe key the refund is simulated: PROCESSING, then COMPLETED after about a minute (when a page loads).

## Notes
- Booking status is stored as `cancelled` and shown as CANCELLED.
- Stripe refunds are written to Stripe's API but were tested with mocks only, not a real Stripe account.
- Email notifications need the MAIL_ settings in `.env`; in-app notifications always work.
- The upcoming movies are sample data with made-up titles and dates (`seed.py`, list `UPCOMING`).
