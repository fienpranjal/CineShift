from app.extensions import db


class Movie(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    overview = db.Column(db.Text, default='')
    poster = db.Column(db.String(300), default='')
    release_date = db.Column(db.Date)  # future date = shown as 'upcoming'


class Theatre(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    city = db.Column(db.String(80), nullable=False)
    layout = db.Column(db.String(20), nullable=False, default='classic', server_default='classic')


class Show(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    movie_id = db.Column(db.ForeignKey('movie.id'), nullable=False)
    theatre_id = db.Column(db.ForeignKey('theatre.id'), nullable=False)
    starts = db.Column(db.DateTime, nullable=False)
    audi = db.Column(db.Integer, nullable=False, default=1, server_default='1')
    cancelled = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    cancel_reason = db.Column(db.String(200))
    movie = db.relationship(Movie)
    theatre = db.relationship(Theatre)


class Booking(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.ForeignKey('users.id'), nullable=False)
    show_id = db.Column(db.ForeignKey('show.id'), nullable=False)
    total = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default='pending', nullable=False)
    created = db.Column(db.DateTime, nullable=False)
    stripe_session = db.Column(db.String(200))
    razorpay_order_id = db.Column(db.String(200))
    razorpay_payment_id = db.Column(db.String(200))
    fee = db.Column(db.Integer, nullable=False, default=0, server_default='0')  # convenience fee in rupees
    cancelled_at = db.Column(db.DateTime)
    cancelled_by = db.Column(db.String(10))  # USER or CINEMA
    cancel_reason = db.Column(db.String(200))
    seat_list = db.Column(db.String(200))  # seats remembered after cancellation
    refund = db.relationship('Refund', uselist=False, back_populates='booking')

    @property
    def paid(self):
        """Ticket price plus convenience fee, in rupees."""
        return self.total + self.fee
    show = db.relationship(Show)
    user = db.relationship('User')
    seats = db.relationship('Seat', cascade='all, delete-orphan')


class Seat(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.ForeignKey('booking.id'), nullable=False)
    show_id = db.Column(db.Integer, nullable=False)
    code = db.Column(db.String(4), nullable=False)
    __table_args__ = (db.UniqueConstraint('show_id', 'code'),)


class Waitlist(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.ForeignKey('users.id'), nullable=False)
    show_id = db.Column(db.ForeignKey('show.id'), nullable=False)
    user = db.relationship('User')
    __table_args__ = (db.UniqueConstraint('user_id', 'show_id'),)


class CancellationRule(db.Model):
    """Single row (id=1) with the admin-configurable cancellation rules."""
    id = db.Column(db.Integer, primary_key=True)
    cancellation_enabled = db.Column(db.Boolean, nullable=False, default=True)
    cutoff_hours = db.Column(db.Integer, nullable=False, default=2)         # no cancellation closer than this
    full_refund_hours = db.Column(db.Integer, nullable=False, default=24)   # full refund at/above this
    full_percent = db.Column(db.Integer, nullable=False, default=100)
    partial_percent = db.Column(db.Integer, nullable=False, default=75)
    convenience_fee = db.Column(db.Integer, nullable=False, default=0)      # rupees per booking
    simulate_failure = db.Column(db.Boolean, nullable=False, default=False)  # demo: make refunds fail
    updated = db.Column(db.DateTime)


class Refund(db.Model):
    """One refund per booking (unique), amounts in paise. Status: PENDING, PROCESSING, COMPLETED, FAILED."""
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.ForeignKey('booking.id'), nullable=False, unique=True)
    user_id = db.Column(db.ForeignKey('users.id'), nullable=False)
    ticket_paise = db.Column(db.Integer, nullable=False)
    fee_paise = db.Column(db.Integer, nullable=False, default=0)       # convenience fee kept (not refunded)
    percent = db.Column(db.Integer, nullable=False)
    charge_paise = db.Column(db.Integer, nullable=False, default=0)    # cancellation charge
    refund_paise = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(10), nullable=False)                  # USER or CINEMA
    status = db.Column(db.String(12), nullable=False, default='PENDING', index=True)
    gateway_ref = db.Column(db.String(100))
    error = db.Column(db.String(300))
    attempts = db.Column(db.Integer, nullable=False, default=0)
    created = db.Column(db.DateTime, nullable=False)
    updated = db.Column(db.DateTime, nullable=False)
    completed_at = db.Column(db.DateTime)
    booking = db.relationship('Booking', back_populates='refund')
    user = db.relationship('User')
    events = db.relationship('RefundEvent', order_by='RefundEvent.id', cascade='all, delete-orphan')


class RefundEvent(db.Model):
    """History of every refund status change."""
    id = db.Column(db.Integer, primary_key=True)
    refund_id = db.Column(db.ForeignKey('refund.id'), nullable=False)
    status = db.Column(db.String(12), nullable=False)
    note = db.Column(db.String(300), default='')
    created = db.Column(db.DateTime, nullable=False)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.ForeignKey('users.id'), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created = db.Column(db.DateTime, nullable=False)
