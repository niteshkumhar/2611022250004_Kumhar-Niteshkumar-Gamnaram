import os
import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from math import ceil

from flask import (
    Flask,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash


LOCKOUT_MINUTES = 15
DEFAULT_CAR_SLOTS = 10
DEFAULT_BIKE_SLOTS = 10
DEMO_USERNAMES = ("attendant", "manager")


def create_app(test_config=None):
    """Create and configure the parking application."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "local-development-key-change-me"),
        DATABASE=os.environ.get(
            "PARKING_DATABASE", os.path.join(app.instance_path, "parking.db")
        ),
    )
    if test_config:
        app.config.update(test_config)

    os.makedirs(app.instance_path, exist_ok=True)
    initialize_database(app)

    @app.teardown_appcontext
    def close_database(_error=None):
        database = g.pop("database", None)
        if database is not None:
            database.close()

    @app.route("/")
    def index():
        if "user_id" in session:
            if session["role"] == "manager":
                return redirect(url_for("manager_dashboard"))
            return redirect(url_for("attendant_dashboard"))
        return render_template("home.html")

    @app.route("/login", methods=("GET", "POST"))
    def login():
        if "user_id" in session:
            return redirect(url_for("index"))

        if request.method == "POST":
            username = request.form.get("username", "").strip().lower()
            password = request.form.get("password", "")
            result, user = authenticate_user(username, password)

            if result == "locked":
                flash("Too many failed attempts. Try again after 15 minutes.", "error")
            elif user is None:
                flash("Incorrect username or password.", "error")
            else:
                session.clear()
                session["user_id"] = user["id"]
                session["username"] = user["username"]
                session["role"] = user["role"]
                return redirect(url_for("index"))

        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        flash("You have been logged out.", "success")
        return redirect(url_for("login"))

    @app.route("/attendant", methods=("GET",))
    @login_required
    @role_required("attendant")
    def attendant_dashboard():
        slots = get_slots()
        return render_template(
            "attendant.html",
            slots=slots,
            exit_preview=get_exit_preview(),
            free_count=sum(slot["vehicle_number"] is None for slot in slots),
            occupied_count=sum(slot["vehicle_number"] is not None for slot in slots),
            now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        )

    @app.route("/manager")
    @login_required
    @role_required("manager")
    def manager_dashboard():
        slots = get_slots()
        parked_vehicles = [slot for slot in slots if slot["vehicle_number"]]
        return render_template(
            "manager.html", slots=slots, parked_vehicles=parked_vehicles
        )

    @app.post("/vehicles/entry")
    @login_required
    @role_required("attendant")
    def vehicle_entry():
        vehicle_number = request.form.get("vehicle_number", "").strip().upper()
        vehicle_type = request.form.get("vehicle_type", "").strip().lower()

        if not vehicle_number:
            flash("Enter a vehicle number.", "error")
            return redirect(url_for("attendant_dashboard"))
        if vehicle_type not in ("car", "bike"):
            flash("Choose Car or Bike as the vehicle type.", "error")
            return redirect(url_for("attendant_dashboard"))

        database = get_database()
        database.execute("BEGIN IMMEDIATE")
        already_parked = database.execute(
            "SELECT 1 FROM slots WHERE vehicle_number = ?", (vehicle_number,)
        ).fetchone()
        if already_parked:
            flash(f"{vehicle_number} is already parked.", "error")
            return redirect(url_for("attendant_dashboard"))

        slot = database.execute(
            """
            SELECT slot_number FROM slots
            WHERE vehicle_type = ? AND vehicle_number IS NULL
            ORDER BY slot_number LIMIT 1
            """,
            (vehicle_type,),
        ).fetchone()
        if slot is None:
            flash(f"No free {vehicle_type} slots are available.", "error")
            return redirect(url_for("attendant_dashboard"))

        database.execute(
            """
            UPDATE slots SET vehicle_number = ?, entry_time = ?
            WHERE slot_number = ? AND vehicle_number IS NULL
            """,
            (
                vehicle_number,
                datetime.now().isoformat(timespec="seconds"),
                slot["slot_number"],
            ),
        )
        database.commit()
        flash(f"{vehicle_number} parked in slot {slot['slot_number']}.", "success")
        return redirect(url_for("attendant_dashboard"))

    @app.post("/vehicles/exit")
    @login_required
    @role_required("attendant")
    def vehicle_exit():
        session.pop("pending_exit", None)
        vehicle_number = request.form.get("vehicle_number", "").strip().upper()
        exit_value = request.form.get("exit_time", "").strip()
        try:
            exit_time = datetime.fromisoformat(exit_value)
        except ValueError:
            flash("Enter a valid exit date and time.", "error")
            return redirect(url_for("attendant_dashboard"))
        if exit_time.tzinfo is not None:
            flash("Enter a valid local exit date and time.", "error")
            return redirect(url_for("attendant_dashboard"))

        database = get_database()
        slot = database.execute(
            "SELECT slot_number, entry_time FROM slots WHERE vehicle_number = ?",
            (vehicle_number,),
        ).fetchone()
        if slot is None:
            flash(f"{vehicle_number or 'That vehicle'} is not currently parked.", "error")
            return redirect(url_for("attendant_dashboard"))

        entry_time = datetime.fromisoformat(slot["entry_time"])
        if exit_time < entry_time:
            flash("Exit time cannot be earlier than the recorded entry time.", "error")
            return redirect(url_for("attendant_dashboard"))

        flash(
            "Charge calculated. Review the amount and confirm after collecting payment.",
            "success",
        )
        session["pending_exit"] = {
            "vehicle_number": vehicle_number,
            "exit_time": exit_time.isoformat(timespec="seconds"),
        }
        return redirect(url_for("attendant_dashboard"))

    @app.post("/vehicles/exit/confirm")
    @login_required
    @role_required("attendant")
    def confirm_vehicle_exit():
        pending_exit = session.get("pending_exit")
        if not pending_exit:
            flash("Calculate the parking charge before confirming payment.", "error")
            return redirect(url_for("attendant_dashboard"))

        vehicle_number = pending_exit["vehicle_number"]
        exit_time = datetime.fromisoformat(pending_exit["exit_time"])
        database = get_database()
        database.execute("BEGIN IMMEDIATE")
        slot = database.execute(
            "SELECT slot_number, entry_time FROM slots WHERE vehicle_number = ?",
            (vehicle_number,),
        ).fetchone()
        if slot is None:
            session.pop("pending_exit", None)
            flash(f"{vehicle_number} is no longer parked.", "error")
            return redirect(url_for("attendant_dashboard"))

        entry_time = datetime.fromisoformat(slot["entry_time"])
        if exit_time < entry_time:
            session.pop("pending_exit", None)
            flash("Exit time cannot be earlier than the recorded entry time.", "error")
            return redirect(url_for("attendant_dashboard"))

        charge = calculate_parking_charge(entry_time, exit_time)
        database.execute(
            """
            UPDATE slots SET vehicle_number = NULL, entry_time = NULL
            WHERE slot_number = ? AND vehicle_number = ?
            """,
            (slot["slot_number"], vehicle_number),
        )
        database.commit()
        session.pop("pending_exit", None)
        flash(
            f"Payment of Rs. {charge} confirmed. {vehicle_number} exited slot {slot['slot_number']}.",
            "success",
        )
        return redirect(url_for("attendant_dashboard"))

    @app.post("/vehicles/exit/cancel")
    @login_required
    @role_required("attendant")
    def cancel_vehicle_exit():
        session.pop("pending_exit", None)
        flash("Charge review cancelled. The vehicle remains parked.", "success")
        return redirect(url_for("attendant_dashboard"))

    return app


def get_database():
    """Return this request's SQLite connection."""
    if "database" not in g:
        g.database = sqlite3.connect(current_app.config["DATABASE"])
        g.database.row_factory = sqlite3.Row
    return g.database


def initialize_database(app):
    """Create the schema and insert initial users and parking spaces."""
    os.makedirs(os.path.dirname(os.path.abspath(app.config["DATABASE"])), exist_ok=True)
    database = sqlite3.connect(app.config["DATABASE"])
    database.row_factory = sqlite3.Row
    database.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('attendant', 'manager'))
        );
        CREATE TABLE IF NOT EXISTS login_attempts (
            username TEXT PRIMARY KEY,
            failed_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT
        );
        CREATE TABLE IF NOT EXISTS slots (
            slot_number TEXT PRIMARY KEY,
            vehicle_type TEXT NOT NULL CHECK (vehicle_type IN ('car', 'bike')),
            vehicle_number TEXT UNIQUE,
            entry_time TEXT
        );
        """
    )

    demo_users = (
        ("attendant", "attendant123", "attendant"),
        ("manager", "manager123", "manager"),
    )
    for username, password, role in demo_users:
        database.execute(
            """
            INSERT OR IGNORE INTO users (username, password_hash, role)
            VALUES (?, ?, ?)
            """,
            (username, generate_password_hash(password), role),
        )

    for prefix, vehicle_type, count in (
        ("C", "car", DEFAULT_CAR_SLOTS),
        ("B", "bike", DEFAULT_BIKE_SLOTS),
    ):
        for number in range(1, count + 1):
            database.execute(
                "INSERT OR IGNORE INTO slots (slot_number, vehicle_type) VALUES (?, ?)",
                (f"{prefix}{number:02d}", vehicle_type),
            )
    database.commit()
    database.close()


def authenticate_user(username, password):
    """Validate credentials and persist a 15-minute lockout after three failures."""
    database = get_database()
    now = datetime.now()
    attempt = database.execute(
        "SELECT failed_attempts, locked_until FROM login_attempts WHERE username = ?",
        (username,),
    ).fetchone()
    if attempt and attempt["locked_until"]:
        locked_until = datetime.fromisoformat(attempt["locked_until"])
        if now < locked_until:
            return "locked", None

    user = database.execute(
        """
        SELECT id, username, password_hash, role FROM users
        WHERE username = ? AND username IN (?, ?)
        """,
        (username,) + DEMO_USERNAMES,
    ).fetchone()
    if user and check_password_hash(user["password_hash"], password):
        database.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
        database.commit()
        return "success", user

    failed_attempts = (
        attempt["failed_attempts"]
        if attempt and attempt["locked_until"] is None
        else 0
    ) + 1
    locked_until = None
    if failed_attempts >= 3:
        locked_until = (now + timedelta(minutes=LOCKOUT_MINUTES)).isoformat(
            timespec="seconds"
        )
    database.execute(
        """
        INSERT INTO login_attempts (username, failed_attempts, locked_until)
        VALUES (?, ?, ?)
        ON CONFLICT(username) DO UPDATE SET
            failed_attempts = excluded.failed_attempts,
            locked_until = excluded.locked_until
        """,
        (username, failed_attempts, locked_until),
    )
    database.commit()
    return ("locked" if locked_until else "invalid"), None


def calculate_parking_charge(entry_time, exit_time):
    """Charge Rs. 20 for the first started hour, then Rs. 10 per extra hour."""
    elapsed_seconds = max(0, (exit_time - entry_time).total_seconds())
    billable_hours = max(1, ceil(elapsed_seconds / 3600))
    return min(100, 20 + (billable_hours - 1) * 10)


def get_slots():
    return get_database().execute(
        "SELECT slot_number, vehicle_type, vehicle_number, entry_time "
        "FROM slots ORDER BY slot_number"
    ).fetchall()


def get_exit_preview():
    pending_exit = session.get("pending_exit")
    if not pending_exit:
        return None

    slot = get_database().execute(
        "SELECT slot_number, entry_time FROM slots WHERE vehicle_number = ?",
        (pending_exit["vehicle_number"],),
    ).fetchone()
    if slot is None:
        session.pop("pending_exit", None)
        flash("That vehicle is no longer parked. Calculate the charge again.", "error")
        return None

    exit_time = datetime.fromisoformat(pending_exit["exit_time"])
    entry_time = datetime.fromisoformat(slot["entry_time"])
    if exit_time < entry_time:
        session.pop("pending_exit", None)
        flash("Exit time cannot be earlier than the recorded entry time.", "error")
        return None

    return {
        "vehicle_number": pending_exit["vehicle_number"],
        "slot_number": slot["slot_number"],
        "entry_time": entry_time.strftime("%d %b %Y, %I:%M %p"),
        "exit_time": exit_time.strftime("%d %b %Y, %I:%M %p"),
        "charge": calculate_parking_charge(entry_time, exit_time),
    }


def login_required(view):
    @wraps(view)
    def wrapped_view(**kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(**kwargs)

    return wrapped_view


def role_required(role):
    def decorator(view):
        @wraps(view)
        def wrapped_view(**kwargs):
            if session.get("role") != role:
                abort(403)
            return view(**kwargs)

        return wrapped_view

    return decorator


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
