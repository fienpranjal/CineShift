from flask import Blueprint, render_template, request, redirect, url_for, flash, current_app
from flask_login import login_user, logout_user
from app.extensions import db, bcrypt
from app.models.user import User

bp = Blueprint('auth', __name__)


def _promote_configured_admin(user):
    admin_email = current_app.config.get('ADMIN_EMAIL', '').strip().lower()
    if admin_email and user.email == admin_email and not user.is_admin:
        user.is_admin = True
        return True
    return False


@bp.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        pw = request.form.get('password', '')
        if not name or '@' not in email or not 8 <= len(pw.encode()) <= 72:
            flash('Enter a name, valid email and a password of 8 to 72 characters.')
        elif User.query.filter_by(email=email).first():
            flash('Email already registered.')
        else:
            u = User(name=name, email=email, password=bcrypt.generate_password_hash(pw).decode())
            db.session.add(u)
            _promote_configured_admin(u)
            db.session.commit()
            login_user(u)
            return redirect(url_for('main.home'))
    return render_template('auth.html', register=True)


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        u = User.query.filter_by(email=request.form.get('email', '').strip().lower()).first()
        if u and bcrypt.check_password_hash(u.password, request.form.get('password', '')):
            if _promote_configured_admin(u):
                db.session.commit()
            login_user(u)
            return redirect(url_for('main.home'))
        flash('Wrong email or password.')
    return render_template('auth.html', register=False)


@bp.post('/logout')
def logout():
    logout_user()
    return redirect(url_for('main.home'))
