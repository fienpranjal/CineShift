"""Adds the movies, theatres and shows for the next 7 days. Safe to run again."""
import os
from datetime import timedelta
from app import create_app
from app.extensions import db
from app.models.cinema import Movie, Theatre, Show, Seat
from app.utils import now

# (title, genre, poster file name in app/static/posters/)
MOVIES = [
    ("MaatruBhumi: May War Rest in Peace", "Action/Drama/War", "maatrubhumi.jpg"),
    ("Yeh Prem Mol Liya", "Drama/Family/Musical/Romantic", "yeh-prem-mol-liya.jpg"),
    ("Avengers: Doomsday", "Action/Adventure/Fantasy/Sci-Fi", "avengers-doomsday.jpg"),
    ("Eetha", "Drama/Musical", "eetha.jpg"),
    ("Ramayana", "Action/Adventure/Drama", "ramayana.jpg"),
]
# (name, city, seat layout key from app/seat_layout.py)
THEATRES = [
    ("Galaxy Cinema", "Mumbai", "classic"),
    ("Starlight Multiplex", "Pune", "compact"),
    ("Grand Palace", "Delhi", "grand"),
    ("Royal Screens", "Jaipur", "royal"),
    ("Sapna Talkies", "Indore", "budget"),
    ("Skyline Max", "Bengaluru", "imax"),
    ("Velvet Lounge Cinema", "Hyderabad", "lounge"),
    ("City Square Movies", "Ahmedabad", "city"),
    ("Metro Vista", "Chennai", "metro"),
    ("Little Studio", "Bhopal", "studio"),
    ("Regal Central", "Kolkata", "regal"),
    ("Family Fun Cinema", "Lucknow", "family"),
]
# Upcoming movies: sample data (made-up titles and dates), no shows until their release.
# (title, genre, days from today until release)
UPCOMING = [
    ("Crimson Horizon", "Action/Thriller", 9),
    ("Echoes of Ladakh", "Adventure/Drama", 16),
    ("The Clockmaker's Daughter", "Fantasy/Mystery", 23),
    ("Laddoo Express 2", "Comedy/Family", 30),
    ("Neon Samurai", "Sci-Fi/Action", 37),
    ("Chhoti Si Baat", "Romance/Drama", 44),
]
TIMES = [(10, 0), (14, 0), (18, 0), (21, 30)]


def get_or_add(model, defaults=None, **key):
    item = model.query.filter_by(**key).first()
    if not item:
        item = model(**key, **(defaults or {}))
        db.session.add(item)
        db.session.flush()
    return item


app = create_app()
with app.app_context():
    movies = []
    for title, genre, image in MOVIES:
        movie = get_or_add(Movie, {"overview": genre}, title=title)
        if os.path.exists(os.path.join(app.static_folder, "posters", image)):
            movie.poster = f"/static/posters/{image}"
        movies.append(movie)
    for title, genre, days in UPCOMING:
        movie = get_or_add(Movie, {"overview": genre}, title=title)
        has_shows = Show.query.filter_by(movie_id=movie.id).first()
        if not has_shows and (movie.release_date is None or movie.release_date <= now().date()):
            movie.release_date = now().date() + timedelta(days=days)
    theatres = []
    for name, city, layout in THEATRES:
        theatre = get_or_add(Theatre, {"layout": layout}, name=name, city=city)
        # keep the old layout if seats were already sold, so existing tickets stay valid
        sold = Seat.query.join(Show, Show.id == Seat.show_id).filter(Show.theatre_id == theatre.id).first()
        if not sold:
            theatre.layout = layout
        theatres.append(theatre)
    today = now().replace(second=0, microsecond=0)
    for day in range(7):
        for i, movie in enumerate(movies):
            for j, theatre in enumerate(theatres):
                for hour, minute in (TIMES[(i + j) % 4], TIMES[(i + j + 2) % 4]):
                    starts = (today + timedelta(days=day)).replace(hour=hour, minute=minute)
                    if starts > now():
                        get_or_add(Show, movie_id=movie.id, theatre_id=theatre.id, starts=starts).audi = i + 1
    db.session.commit()
    print(f"Done: {Movie.query.count()} movies, {Theatre.query.count()} theatres, {Show.query.count()} shows.")
