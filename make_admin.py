from app import create_app
from app.extensions import db
from app.models.user import User

app = create_app()
with app.app_context():
    u = User.query.filter_by(email='praprapra120@gmail.com').first()
    if u:
        u.is_admin = True
        db.session.commit()
        print(f'Success! {u.name} is now admin.')
    else:
        print('User not found. Make sure you registered first.')
