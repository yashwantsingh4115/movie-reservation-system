# Movie Reservation System

A backend API for booking movie tickets, built with Python, Flask and SQLite.

Project idea: https://roadmap.sh/projects/movie-reservation-system

## Setup

```bash
pip install -r requirements.txt
python app.py
```

The server runs on `http://127.0.0.1:5000`. An admin account is created on the first run: `admin@example.com` / `admin123`. Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` before the first run to change it.

## Endpoints

| Method | URL | Access |
|---|---|---|
| POST | /signup, /login | Public |
| GET | /movies?date=YYYY-MM-DD&genre=Action | Public |
| GET | /showtimes/{id}/seats | Public |
| POST | /showtimes/{id}/reservations | User |
| GET | /reservations | User |
| DELETE | /reservations/{id} | User |
| POST | /movies | Admin |
| PUT, DELETE | /movies/{id} | Admin |
| POST | /movies/{id}/showtimes | Admin |
| DELETE | /showtimes/{id} | Admin |
| POST | /users/{id}/promote | Admin |
| GET | /admin/reservations, /admin/report | Admin |

Send the token from `/login` as `Authorization: Bearer <token>`.

## Request bodies

```json
{"email": "user@example.com", "password": "secret123"}
{"title": "Inception", "description": "A dream heist", "poster_url": "https://example.com/p.jpg", "genre": "Sci-Fi", "duration": 148}
{"hall": 1, "start_time": "2027-01-15 18:30", "total_seats": 50, "price": 200}
{"seats": [4, 5]}
```

## Design notes

- A seat cannot be booked twice because `(showtime_id, seat)` is the primary key of `booked_seats`.
- Two shows cannot overlap in the same hall.
- Cancelling a reservation frees its seats but keeps the record.
