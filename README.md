# 🎬 CineShift — Movie Ticket Booking System

A full-stack movie ticket booking web app built with Flask.

## Features

- Browse and search movies
- View shows by theatre
- Book, reschedule, and cancel tickets
- Waitlist with email notification on seat availability
- Admin panel to manage movies, theatres, and shows
- TMDB API integration for movie data
- Dark cinematic UI

## Tech Stack

- **Backend** — Flask, SQLAlchemy, Flask-Migrate, Flask-Login
- **Database** — SQLite (dev)
- **Email** — Flask-Mail (Gmail SMTP)
- **Payments** — Razorpay (primary) and Stripe
- **UI** — Bootstrap 5, custom dark theme

## Setup

```bash
# 1. Clone the repo
git clone https://github.com/your-username/cineshift.git
cd cineshift

# 2. Create and activate virtual environment
python -m venv venv
venv\Scripts\activate        # Windows
source venv/bin/activate     # Mac/Linux

# 3. Install dependencies
pip install -r requirements.txt

# 4. Create .env file
cp .env.example .env
# Fill in your keys in .env

# 5. Run the app
python run.py
```

## Environment Variables

Create a `.env` file with:

```
SECRET_KEY=your-secret-key
DATABASE_URL=sqlite:///cineshift.db
TMDB_API_KEY=your-tmdb-api-key
STRIPE_SECRET_KEY=your-stripe-secret-key
STRIPE_PUBLISHABLE_KEY=your-stripe-publishable-key
RAZORPAY_KEY_ID=your-razorpay-key-id
RAZORPAY_KEY_SECRET=your-razorpay-key-secret
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=True
MAIL_USERNAME=your-email@gmail.com
MAIL_PASSWORD=your-app-password
MAIL_DEFAULT_SENDER=your-email@gmail.com
```

## Deploying to Render

Create a Blueprint from this repository's `render.yaml`. It provisions the web service and PostgreSQL database, generates `SECRET_KEY`, and prompts for `TMDB_API_KEY`; enter the replacement key in Render rather than committing it. The free PostgreSQL database expires after 30 days, so upgrade it before then if you need to keep data. Add both `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` in the Render service's Environment settings to enable Razorpay payments. Make sure `DEMO_PAYMENTS` is `False` there; if it is `True`, the app deliberately shows the demo checkout. Keep the secret private; use test-mode keys while validating checkout, then set live-mode keys when ready.

## Admin Setup

After registering, run:

```bash
python make_admin.py
```

If there is more than one account, pass the exact registered email:

```bash
python make_admin.py your-email@example.com
```

On Render, you can grant admin access without Shell:

1. Open your web service in the Render Dashboard and go to **Environment**.
2. Add `ADMIN_EMAIL` with the exact email address of your registered account.
3. Save the change and let Render redeploy. Log out and back in; the matching account is promoted on login.

For local development, the `make_admin.py` command above is still available.

In **Admin > Import from TMDB**, search by movie title. A unique exact match is added automatically with its poster, overview, and release date. If there is no exact match or multiple exact matches, choose the correct result manually.

## Notes for this version
- Seat tiers and prices: `app/seat_layout.py`
- Set `DEMO_PAYMENTS=True` in `.env` for local testing only (books without charging). Otherwise, configure both Razorpay environment variables to use Razorpay checkout; Razorpay takes precedence if both gateways are configured.
- Tables are created automatically. Use a new, empty database: tables from an older version are not migrated.
- Without mail settings, waitlist emails are skipped.
- Prices are in INR. Razorpay payments are verified server-side and refunds are sent to the original payment method.

## Cancellation & refunds
- Customers cancel from **My Bookings** (popup shows charge and refund, with a countdown timer).
- Rules (default): 24h or more before show = 100% refund, 2 to 24h = 75%, under 2h = no cancellation.
  Admin can change these in **Admin > Cancellations & Refunds**, which also tracks refunds
  (PENDING, PROCESSING, COMPLETED, FAILED), retries failed ones and cancels shows with full refunds.
- Convenience fee (admin setting, default 0) is never refunded on customer cancellations.
- Run `python test_cancellation.py` to check all rules.
