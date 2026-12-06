from sqlalchemy import or_
from flask import Blueprint, render_template, request
from app.extensions import db
from app.models.cinema import Movie, Show, Theatre
from app.seat_layout import get_layout
from app.utils import now

bp = Blueprint('main', __name__)


def split_movies(q=''):
    """(now showing, upcoming) movies. A movie with a future release date is 'upcoming'."""
    today = now().date()
    base = Movie.query.filter(Movie.title.ilike(f'%{q}%'))
    showing = base.filter(or_(Movie.release_date.is_(None), Movie.release_date <= today)).order_by(Movie.id.desc()).all()
    upcoming = base.filter(Movie.release_date > today).order_by(Movie.release_date, Movie.id).all()
    return showing, upcoming


@bp.route('/')
def home():
    showing, upcoming = split_movies()
    featured = sorted(showing, key=lambda m: not m.poster)[:4]
    return render_template('home.html', featured=featured, upcoming=upcoming)


@bp.route('/movies')
def movies():
    q = request.args.get('q', '').strip()
    showing, upcoming = split_movies(q)
    return render_template('movies.html', movies=showing, upcoming=upcoming, q=q)


@bp.route('/theatres')
def theatres():
    shows = Show.query.filter(Show.starts > now(), Show.cancelled.is_(False)).order_by(Show.starts).all()
    playing = {}
    for s in shows:
        playing.setdefault(s.theatre_id, {})[s.movie_id] = s.movie
    return render_template('theatres.html', layouts=get_layout, theatres=Theatre.query.all(), playing=playing)


@bp.route('/movies/<int:movie_id>')
def movie(movie_id):
    m = db.get_or_404(Movie, movie_id)
    shows = Show.query.filter(Show.movie_id == m.id, Show.starts > now(), Show.cancelled.is_(False)).order_by(Show.starts).all()
    theatres = {}
    for s in shows:
        theatres.setdefault(s.theatre, []).append(s)
    return render_template('movie.html', m=m, theatres=theatres, today=now().date())
