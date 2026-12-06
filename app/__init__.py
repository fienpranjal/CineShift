from flask import Flask
from sqlalchemy import inspect, text
from config import Config
from app.extensions import db, migrate, login_manager, bcrypt, csrf, mail


# (table, column, column definition) added after earlier versions; applied automatically at start-up
NEW_COLUMNS = (
    ('theatre', 'layout', "VARCHAR(20) NOT NULL DEFAULT 'classic'"),
    ('show', 'audi', 'INTEGER NOT NULL DEFAULT 1'),
    ('show', 'cancelled', 'BOOLEAN NOT NULL DEFAULT FALSE'),
    ('show', 'cancel_reason', 'VARCHAR(200)'),
    ('movie', 'release_date', 'DATE'),
    ('booking', 'fee', 'INTEGER NOT NULL DEFAULT 0'),
    ('booking', 'razorpay_order_id', 'VARCHAR(200)'),
    ('booking', 'razorpay_payment_id', 'VARCHAR(200)'),
    ('booking', 'cancelled_at', 'TIMESTAMP'),
    ('booking', 'cancelled_by', 'VARCHAR(10)'),
    ('booking', 'cancel_reason', 'VARCHAR(200)'),
    ('booking', 'seat_list', 'VARCHAR(200)'),
)


def upgrade_old_database():
    """Add columns introduced in newer versions to a database made by an earlier one."""
    for table, column, ddl in NEW_COLUMNS:
        if column not in {c['name'] for c in inspect(db.engine).get_columns(table)}:
            quoted = db.engine.dialect.identifier_preparer.quote(table)
            db.session.execute(text(f'ALTER TABLE {quoted} ADD COLUMN {column} {ddl}'))
            db.session.commit()


def create_app(config=Config):
    app = Flask(__name__)
    app.config.from_object(config)
    for ext in (db, login_manager, bcrypt, csrf, mail):
        ext.init_app(app)
    migrate.init_app(app, db)
    login_manager.login_view = 'auth.login'

    from app.models.user import User
    from app.models import cinema  # noqa: F401
    from app.routes.auth import bp as auth
    from app.routes.main import bp as main
    from app.routes.booking import bp as booking
    from app.routes.admin import bp as admin
    for bp in (auth, main, booking, admin):
        app.register_blueprint(bp)

    @login_manager.user_loader
    def load(uid):
        return db.session.get(User, int(uid))

    from app.refunds import money, iso, get_rules
    from app.models.cinema import Notification
    app.jinja_env.filters['paise'] = money
    app.jinja_env.filters['iso'] = iso

    @app.context_processor
    def unread_count():
        from flask_login import current_user
        n = 0
        if current_user.is_authenticated:
            n = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
        return {'unread': n}

    with app.app_context():
        db.create_all()
        upgrade_old_database()
        get_rules()
    return app
