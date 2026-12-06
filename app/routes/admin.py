from datetime import datetime
import requests
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, current_app
from flask_login import login_required, current_user
from app.extensions import db
from app.seat_layout import LAYOUTS
from app.models.cinema import Movie, Theatre, Show, Booking, Waitlist

bp = Blueprint('admin', __name__, url_prefix='/admin')


@bp.before_request
@login_required
def only_admin():
    if not current_user.is_admin:
        abort(403)


@bp.route('/')
def index():
    q, results = request.args.get('tmdb', '').strip(), []
    if q:
        try:
            results = _search_tmdb(q)[:6]
        except (requests.RequestException, ValueError):
            current_app.logger.exception('TMDB search failed')
            flash('TMDB search failed. Check TMDB_API_KEY and your connection.')
    return _render_admin(results)


@bp.post('/tmdb/import')
def import_tmdb():
    q = request.form.get('tmdb', '').strip()
    if not q:
        flash('Enter a movie title to search TMDB.')
        return redirect(url_for('admin.index'))

    try:
        results = _search_tmdb(q)
    except (requests.RequestException, ValueError):
        current_app.logger.exception('TMDB search failed')
        flash('TMDB search failed. Check TMDB_API_KEY and your connection.')
        return redirect(url_for('admin.index'))

    exact_matches = [movie for movie in results
                     if _normalize_title(movie.get('title', '')) == _normalize_title(q)]
    if len(exact_matches) == 1:
        result = exact_matches[0]
        title = result['title'].strip()
        existing = Movie.query.filter(db.func.lower(Movie.title) == title.lower()).first()
        if existing:
            flash(f'{title} is already in your movie list.')
            return redirect(url_for('admin.index'))

        release_date = result.get('release_date', '')
        try:
            release_date = datetime.strptime(release_date, '%Y-%m-%d').date() if release_date else None
        except ValueError:
            release_date = None
        poster_path = result.get('poster_path')
        poster = current_app.config['TMDB_IMAGE_BASE_URL'] + poster_path if poster_path else ''
        item = Movie(title=title, overview=result.get('overview', ''), poster=poster,
                     release_date=release_date)
        db.session.add(item)
        db.session.commit()
        flash(f'Added {title} from TMDB.')
        return redirect(url_for('admin.index'))

    if exact_matches:
        results = exact_matches[:6]
        flash('Multiple exact title matches found. Choose the correct movie below.')
    else:
        results = results[:6]
        flash('No exact title match found. Choose a result below or refine your search.')
    return _render_admin(results)


def _search_tmdb(query):
    key = current_app.config.get('TMDB_API_KEY')
    if not key:
        raise ValueError('TMDB_API_KEY is not configured')
    response = requests.get(current_app.config['TMDB_BASE_URL'] + '/search/movie',
                            params={'api_key': key, 'query': query}, timeout=10)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get('results'), list):
        raise ValueError('TMDB returned an invalid search response')
    return payload['results']


def _normalize_title(title):
    if not isinstance(title, str):
        return ''
    return ' '.join(title.split()).casefold()


def _render_admin(results=None):
    return render_template('admin.html', layouts=LAYOUTS, movies=Movie.query.all(), theatres=Theatre.query.all(),
                           shows=Show.query.order_by(Show.starts).all(), results=results or [])


@bp.post('/add/<kind>')
def add(kind):
    f = {k: v.strip() for k, v in request.form.items()}
    try:
        if kind == 'movie':
            poster = f.get('poster', '')
            if not f['title'] or (poster and not poster.startswith('https://')):
                raise ValueError
            release = f.get('release_date')
            item = Movie(title=f['title'], overview=f.get('overview', ''), poster=poster,
                         release_date=datetime.strptime(release, '%Y-%m-%d').date() if release else None)
        elif kind == 'theatre':
            if not f['name'] or not f['city']:
                raise ValueError
            if f.get('layout') not in LAYOUTS:
                raise ValueError
            item = Theatre(name=f['name'], city=f['city'], layout=f['layout'])
        elif kind == 'show':
            m = db.session.get(Movie, int(f['movie']))
            t = db.session.get(Theatre, int(f['theatre']))
            audi = int(f['audi'])
            if not m or not t or not 1 <= audi <= 20:
                raise ValueError
            item = Show(movie=m, theatre=t, starts=datetime.fromisoformat(f['starts']), audi=audi)
        else:
            abort(404)
    except (KeyError, ValueError):
        flash('Please fill all fields correctly (poster must be an https link).')
    else:
        db.session.add(item)
        db.session.commit()
        flash('Added.')
    return redirect(url_for('admin.index'))


@bp.post('/delete/<kind>/<int:item_id>')
def delete(kind, item_id):
    model = {'movie': Movie, 'theatre': Theatre, 'show': Show}.get(kind) or abort(404)
    item = db.get_or_404(model, item_id)
    if kind == 'show':
        used = Booking.query.filter_by(show_id=item.id).first()
    else:
        used = Show.query.filter(getattr(Show, kind + '_id') == item.id).first()
    if used:
        flash('Cannot delete: it has shows or bookings.')
    else:
        if kind == 'show':
            Waitlist.query.filter_by(show_id=item.id).delete()
        db.session.delete(item)
        db.session.commit()
    return redirect(url_for('admin.index'))


# ---------------------------------------------------------------- cancellations and refunds
from sqlalchemy import func  # noqa: E402
from app.models.cinema import Refund  # noqa: E402
from app.refunds import CancelError, advance_refunds, cancel_show, get_rules, process_refund  # noqa: E402
from app.utils import now  # noqa: E402


@bp.route('/cancellations')
def cancellations():
    advance_refunds()
    status = request.args.get('status', '').upper()
    q = request.args.get('q', '').strip()
    refunds = Refund.query.order_by(Refund.id.desc())
    if status in ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED'):
        refunds = refunds.filter_by(status=status)
    counts = dict(db.session.query(Refund.status, func.count(Refund.id)).group_by(Refund.status).all())
    shows = (Show.query.join(Movie).filter(Show.starts > now(), Show.cancelled.is_(False), Movie.title.ilike(f'%{q}%'))
             .order_by(Show.starts).limit(40).all())
    active = dict(db.session.query(Booking.show_id, func.count(Booking.id))
                  .filter(Booking.status == 'confirmed').group_by(Booking.show_id).all())
    cancelled = Show.query.filter(Show.cancelled.is_(True)).order_by(Show.starts.desc()).limit(20).all()
    return render_template('admin_cancellations.html', rules=get_rules(), refunds=refunds.limit(100).all(),
                           counts=counts, status=status, shows=shows, active=active, q=q, cancelled=cancelled)


@bp.post('/cancellations/rules')
def save_rules():
    rules = get_rules()
    try:
        cutoff, full_h = int(request.form['cutoff_hours']), int(request.form['full_refund_hours'])
        full_p, part_p = int(request.form['full_percent']), int(request.form['partial_percent'])
        fee = int(request.form['convenience_fee'])
        if not (0 <= cutoff < full_h <= 720 and 0 <= part_p <= full_p <= 100 and 0 <= fee <= 500):
            raise ValueError
    except (KeyError, ValueError):
        flash('Invalid rules: the cutoff must be below the full-refund time, the partial refund cannot '
              'exceed the full refund, percentages are 0 to 100 and the fee is 0 to 500.')
        return redirect(url_for('admin.cancellations'))
    rules.cutoff_hours, rules.full_refund_hours, rules.full_percent, rules.partial_percent = cutoff, full_h, full_p, part_p
    rules.convenience_fee = fee
    rules.cancellation_enabled = 'cancellation_enabled' in request.form
    rules.simulate_failure = 'simulate_failure' in request.form
    rules.updated = now()
    db.session.commit()
    flash('Cancellation rules saved. They apply to all future cancellations.')
    return redirect(url_for('admin.cancellations'))


@bp.post('/refunds/<int:refund_id>/retry')
def retry_refund(refund_id):
    r = db.get_or_404(Refund, refund_id)
    if r.status != 'FAILED':
        flash('Only failed refunds can be retried.')
    else:
        r = process_refund(r.id)
        flash(f'Retry sent. Refund is now {r.status}.')
    return redirect(request.referrer or url_for('admin.cancellations'))


@bp.post('/shows/<int:show_id>/cancel')
def cancel_show_route(show_id):
    reason = request.form.get('reason', '').strip()
    if not reason:
        flash('Please give a reason for cancelling the show.')
        return redirect(url_for('admin.cancellations'))
    try:
        done, failed = cancel_show(show_id, reason)
    except CancelError as e:
        flash(e.message)
    else:
        flash(f'Show cancelled. {done} booking(s) refunded in full' + (f', {failed} need attention.' if failed else '.'))
    return redirect(url_for('admin.cancellations'))
