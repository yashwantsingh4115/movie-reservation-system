import secrets
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from flask import Flask, abort, g, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from db import close_db, get_db, init_db

app = Flask(__name__)
app.teardown_appcontext(close_db)

TIME_FORMAT = "%Y-%m-%d %H:%M"


@app.errorhandler(HTTPException)
def handle_error(error):
    return jsonify(error=error.description), error.code


def get_body(*fields):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, "Request body must be JSON")
    for field in fields:
        if data.get(field) in (None, ""):
            abort(400, f"{field} is required")
    return data


def check_text(data, *fields):
    for field in fields:
        if not isinstance(data[field], str):
            abort(400, f"{field} must be text")


def check_number(data, *fields):
    for field in fields:
        if type(data[field]) is not int or data[field] <= 0:
            abort(400, f"{field} must be a positive number")


def find_one(table, item_id):
    row = get_db().execute(f"SELECT * FROM {table} WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        abort(404, "Not found")
    return row


def now():
    return datetime.now().strftime(TIME_FORMAT)


def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        token = request.headers.get("Authorization", "").replace("Bearer ", "")
        user = get_db().execute("SELECT * FROM users WHERE token = ?", (token,)).fetchone()
        if user is None:
            abort(401, "Please log in")
        g.user = user
        return func(*args, **kwargs)
    return wrapper


def admin_required(func):
    @wraps(func)
    @login_required
    def wrapper(*args, **kwargs):
        if g.user["role"] != "admin":
            abort(403, "Admin access only")
        return func(*args, **kwargs)
    return wrapper


@app.post("/signup")
def signup():
    data = get_body("email", "password")
    check_text(data, "email", "password")
    if len(data["password"]) < 6:
        abort(400, "Password must be at least 6 characters")

    db = get_db()
    try:
        db.execute(
            "INSERT INTO users (email, password) VALUES (?, ?)",
            (data["email"].lower(), generate_password_hash(data["password"])),
        )
        db.commit()
    except sqlite3.IntegrityError:
        abort(409, "Email already registered")
    return jsonify(message="Account created"), 201


@app.post("/login")
def login():
    data = get_body("email", "password")
    check_text(data, "email", "password")
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email = ?", (data["email"].lower(),)).fetchone()
    if user is None or not check_password_hash(user["password"], data["password"]):
        abort(401, "Wrong email or password")

    token = secrets.token_hex(32)
    db.execute("UPDATE users SET token = ? WHERE id = ?", (token, user["id"]))
    db.commit()
    return jsonify(token=token)


@app.post("/users/<int:user_id>/promote")
@admin_required
def promote(user_id):
    find_one("users", user_id)
    db = get_db()
    db.execute("UPDATE users SET role = 'admin' WHERE id = ?", (user_id,))
    db.commit()
    return jsonify(message="User is now an admin")


def movie_values():
    data = get_body("title", "description", "poster_url", "genre", "duration")
    check_text(data, "title", "description", "poster_url", "genre")
    check_number(data, "duration")
    return (data["title"], data["description"], data["poster_url"], data["genre"], data["duration"])


@app.post("/movies")
@admin_required
def add_movie():
    db = get_db()
    cursor = db.execute(
        "INSERT INTO movies (title, description, poster_url, genre, duration) VALUES (?, ?, ?, ?, ?)",
        movie_values(),
    )
    db.commit()
    return jsonify(id=cursor.lastrowid), 201


@app.put("/movies/<int:movie_id>")
@admin_required
def update_movie(movie_id):
    movie = find_one("movies", movie_id)
    values = movie_values()
    db = get_db()
    if values[4] != movie["duration"]:
        if db.execute("SELECT 1 FROM showtimes WHERE movie_id = ?", (movie_id,)).fetchone():
            abort(409, "Cannot change duration of a movie that has showtimes")
    db.execute(
        "UPDATE movies SET title = ?, description = ?, poster_url = ?, genre = ?, duration = ? WHERE id = ?",
        values + (movie_id,),
    )
    db.commit()
    return jsonify(message="Movie updated")


def has_bookings(column, value):
    query = f"""
        SELECT 1 FROM reservations r
        JOIN showtimes s ON s.id = r.showtime_id
        WHERE s.{column} = ? AND r.status = 'active'
    """
    return get_db().execute(query, (value,)).fetchone() is not None


@app.delete("/movies/<int:movie_id>")
@admin_required
def delete_movie(movie_id):
    find_one("movies", movie_id)
    if has_bookings("movie_id", movie_id):
        abort(409, "Movie has reservations")
    db = get_db()
    db.execute("DELETE FROM movies WHERE id = ?", (movie_id,))
    db.commit()
    return jsonify(message="Movie deleted")


@app.get("/movies")
def list_movies():
    date = request.args.get("date", datetime.now().strftime("%Y-%m-%d"))
    genre = request.args.get("genre")
    query = """
        SELECT m.id AS movie_id, m.title, m.description, m.poster_url, m.genre,
               s.id AS showtime_id, s.hall, s.start_time, s.price
        FROM movies m JOIN showtimes s ON s.movie_id = m.id
        WHERE date(s.start_time) = ?
    """
    params = [date]
    if genre:
        query += " AND lower(m.genre) = lower(?)"
        params.append(genre)

    movies = {}
    for row in get_db().execute(query + " ORDER BY s.start_time", params):
        movie = movies.setdefault(row["movie_id"], {
            "id": row["movie_id"],
            "title": row["title"],
            "description": row["description"],
            "poster_url": row["poster_url"],
            "genre": row["genre"],
            "showtimes": [],
        })
        movie["showtimes"].append({
            "id": row["showtime_id"],
            "hall": row["hall"],
            "start_time": row["start_time"],
            "price": row["price"],
        })
    return jsonify(list(movies.values()))


@app.post("/movies/<int:movie_id>/showtimes")
@admin_required
def add_showtime(movie_id):
    movie = find_one("movies", movie_id)
    data = get_body("hall", "start_time", "total_seats", "price")
    check_number(data, "hall", "total_seats", "price")
    try:
        start = datetime.strptime(str(data["start_time"]), TIME_FORMAT)
    except ValueError:
        abort(400, "start_time must be YYYY-MM-DD HH:MM")
    if start <= datetime.now():
        abort(400, "Showtime must be in the future")

    end = start + timedelta(minutes=movie["duration"])
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    rows = db.execute(
        "SELECT s.start_time, m.duration FROM showtimes s JOIN movies m ON m.id = s.movie_id WHERE s.hall = ?",
        (data["hall"],),
    )
    for row in rows:
        other_start = datetime.strptime(row["start_time"], TIME_FORMAT)
        other_end = other_start + timedelta(minutes=row["duration"])
        if start < other_end and other_start < end:
            abort(409, "Hall is already booked at this time")

    cursor = db.execute(
        "INSERT INTO showtimes (movie_id, hall, start_time, total_seats, price) VALUES (?, ?, ?, ?, ?)",
        (movie_id, data["hall"], start.strftime(TIME_FORMAT), data["total_seats"], data["price"]),
    )
    db.commit()
    return jsonify(id=cursor.lastrowid), 201


@app.delete("/showtimes/<int:showtime_id>")
@admin_required
def delete_showtime(showtime_id):
    find_one("showtimes", showtime_id)
    if has_bookings("id", showtime_id):
        abort(409, "Showtime has reservations")
    db = get_db()
    db.execute("DELETE FROM showtimes WHERE id = ?", (showtime_id,))
    db.commit()
    return jsonify(message="Showtime deleted")


@app.get("/showtimes/<int:showtime_id>/seats")
def available_seats(showtime_id):
    showtime = find_one("showtimes", showtime_id)
    rows = get_db().execute("SELECT seat FROM booked_seats WHERE showtime_id = ?", (showtime_id,))
    booked = {row["seat"] for row in rows}
    free = [seat for seat in range(1, showtime["total_seats"] + 1) if seat not in booked]
    return jsonify(available=free)


@app.post("/showtimes/<int:showtime_id>/reservations")
@login_required
def reserve(showtime_id):
    showtime = find_one("showtimes", showtime_id)
    if showtime["start_time"] <= now():
        abort(400, "This show has already started")

    seats = get_body("seats")["seats"]
    if not isinstance(seats, list) or not seats:
        abort(400, "seats must be a list of seat numbers")
    for seat in seats:
        if type(seat) is not int or not 1 <= seat <= showtime["total_seats"]:
            abort(400, f"Invalid seat: {seat}")
    if len(seats) != len(set(seats)):
        abort(400, "Same seat selected twice")

    db = get_db()
    amount = showtime["price"] * len(seats)
    try:
        with db:
            cursor = db.execute(
                "INSERT INTO reservations (user_id, showtime_id, amount) VALUES (?, ?, ?)",
                (g.user["id"], showtime_id, amount),
            )
            db.executemany(
                "INSERT INTO booked_seats (showtime_id, seat, reservation_id) VALUES (?, ?, ?)",
                [(showtime_id, seat, cursor.lastrowid) for seat in seats],
            )
    except sqlite3.IntegrityError:
        abort(409, "One or more seats are already booked")
    return jsonify(id=cursor.lastrowid, amount=amount), 201


def get_reservations(user_id=None):
    query = """
        SELECT r.id, u.email, m.title, s.start_time, r.amount, r.status,
               group_concat(b.seat) AS seats
        FROM reservations r
        JOIN users u ON u.id = r.user_id
        JOIN showtimes s ON s.id = r.showtime_id
        JOIN movies m ON m.id = s.movie_id
        LEFT JOIN booked_seats b ON b.reservation_id = r.id
    """
    params = []
    if user_id:
        query += " WHERE r.user_id = ?"
        params.append(user_id)
    rows = get_db().execute(query + " GROUP BY r.id ORDER BY s.start_time", params)
    return [dict(row) for row in rows]


@app.get("/reservations")
@login_required
def my_reservations():
    return jsonify(get_reservations(g.user["id"]))


@app.delete("/reservations/<int:reservation_id>")
@login_required
def cancel(reservation_id):
    reservation = find_one("reservations", reservation_id)
    if reservation["user_id"] != g.user["id"]:
        abort(404, "Not found")
    if reservation["status"] != "active":
        abort(400, "Reservation is already cancelled")
    if find_one("showtimes", reservation["showtime_id"])["start_time"] <= now():
        abort(400, "Only upcoming reservations can be cancelled")

    db = get_db()
    with db:
        db.execute("UPDATE reservations SET status = 'cancelled' WHERE id = ?", (reservation_id,))
        db.execute("DELETE FROM booked_seats WHERE reservation_id = ?", (reservation_id,))
    return jsonify(message="Reservation cancelled")


@app.get("/admin/reservations")
@admin_required
def all_reservations():
    return jsonify(get_reservations())


@app.get("/admin/report")
@admin_required
def report():
    rows = get_db().execute("""
        SELECT s.id AS showtime_id, m.title, s.start_time, s.total_seats AS capacity,
               (SELECT COUNT(*) FROM booked_seats b WHERE b.showtime_id = s.id) AS booked,
               (SELECT COALESCE(SUM(amount), 0) FROM reservations r
                WHERE r.showtime_id = s.id AND r.status = 'active') AS revenue
        FROM showtimes s JOIN movies m ON m.id = s.movie_id
        ORDER BY s.start_time
    """)
    shows = [dict(row) for row in rows]
    return jsonify(shows=shows, total_revenue=sum(show["revenue"] for show in shows))


init_db()

if __name__ == "__main__":
    app.run()
