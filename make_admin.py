import sys

from app import create_app
from app.extensions import db
from app.models.user import User

app = create_app()
with app.app_context():
    users = User.query.order_by(User.id).all()
    email = sys.argv[1].strip().lower() if len(sys.argv) > 1 else None

    if not email:
        if len(users) == 1:
            email = users[0].email
        elif users:
            print('Registered users:')
            for user in users:
                status = 'admin' if user.is_admin else 'user'
                print(f'  {user.email} ({status})')
            email = input('Email to make admin: ').strip().lower()
        else:
            print('No users found. Register first, then run this script.')
            raise SystemExit(1)

    u = User.query.filter_by(email=email).first()
    if u:
        u.is_admin = True
        db.session.commit()
        print(f'Success! {u.name} is now admin.')
    else:
        print(f'User not found: {email}. Make sure you registered first.')
        raise SystemExit(1)
