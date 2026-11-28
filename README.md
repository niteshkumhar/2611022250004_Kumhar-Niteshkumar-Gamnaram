# 🅿️ M5 Mall Smart Parking Manager

A simple, secure web application that helps a shopping mall manage its parking area. **Attendants** record vehicles entering and leaving, and the system **allots slots and calculates parking charges automatically**. **Managers** get a read-only view of everything that is parked.

Built with **Python, Flask and SQLite** as the project for *E1CAB603 – Mastering Python: From Basics to Advanced* (MCA Semester I, Alliance School of Advanced Computing, Alliance University).

> **Author:** Kumhar Niteshkumar Gamnaram

---

## 📑 Table of Contents

- [Features](#-features)
- [Screenshots](#-screenshots)
- [Tech Stack](#-tech-stack)
- [Project Structure](#-project-structure)
- [Getting Started](#-getting-started)
- [Demo Accounts](#-demo-accounts)
- [How It Works](#-how-it-works)
- [Database Design](#-database-design)
- [Routes](#-routes)
- [Testing](#-testing)
- [Configuration](#-configuration)
- [Future Improvements](#-future-improvements)

---

## ✨ Features

| Area | What the app does |
| --- | --- |
| **Login & Session** | Username/password login, error message for wrong details, **account locked for 15 minutes after 3 failed attempts**. Only logged-in users can open other pages; **Logout ends the session**. |
| **Parking Slots** | Table of all **20 slots** (10 car + 10 bike) showing Slot Number, Type, Status (Free / Occupied) and the vehicle number when occupied. |
| **Vehicle Entry** | Attendant enters vehicle number and type. The **first free slot of that type** is allotted and the entry time is recorded. A vehicle that is already parked cannot be entered again, and entry is refused when all slots of that type are full. |
| **Vehicle Exit & Charges** | Attendant enters the exit time (editable so long stays can be tested). **Rs. 20 for the first hour + Rs. 10 per extra hour**, part hours count as full hours, **maximum Rs. 100**. Exit is a two-step process: review the charge, then mark it paid to free the slot. |
| **Dashboards** | **Attendant:** free and occupied slot counts plus entry/exit forms. **Manager:** all parked vehicles with slot number and entry time, and *cannot* enter or exit vehicles. |
| **Code Quality** | Meaningful function names, comments/docstrings, HTML templates separate from Python logic, and unit tests. |

---

## 📸 Screenshots

### Home page
![Home page](screenshots/01-home.png)

### Login
![Login page](screenshots/02-login.png)

**Wrong credentials show an error (and the account locks after 3 failed attempts):**

![Login error](screenshots/03-login-error.png)

### Attendant dashboard
Free/occupied counts, vehicle entry form, vehicle exit form and the full slot table.

![Attendant dashboard](screenshots/04-attendant-dashboard.png)

**Duplicate entry is refused:**

![Duplicate entry refused](screenshots/05-duplicate-entry.png)

### Exit and charge review
The charge is calculated first (here 2 h 10 min → 3 billable hours → **Rs. 40**), then the attendant confirms payment.

![Charge review](screenshots/06-charge-review.png)

**After payment the slot is freed:**

![Payment confirmed](screenshots/07-payment-confirmed.png)

### Manager dashboard
Read-only view of all parked vehicles with slot number and entry time.

![Manager dashboard](screenshots/08-manager-dashboard.png)

---

## 🛠 Tech Stack

| Layer | Technology |
| --- | --- |
| Language | Python 3 |
| Web framework | Flask 3 |
| Database | SQLite (`sqlite3` module) |
| Templates | Jinja2 (HTML) |
| Styling | Plain CSS |
| Security | Werkzeug password hashing, Flask sessions |
| Testing | `unittest` |

---

## 📁 Project Structure

```text
.
├── app.py                 # Flask app: routes, database helpers, business logic
├── requirements.txt       # Python dependencies
├── README.md
├── screenshots/           # Images used in this README
├── static/
│   └── style.css          # Styling
├── templates/
│   ├── base.html          # Shared layout (top bar, flash messages)
│   ├── home.html          # Landing page
│   ├── login.html         # Login form
│   ├── attendant.html     # Attendant dashboard
│   └── manager.html       # Manager dashboard
├── instance/
│   └── parking.db         # SQLite database (created automatically)
└── tests/
    └── test_app.py        # Unit tests
```

---

## 🚀 Getting Started

**Prerequisites:** Python 3.9+ and `pip`.

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # Windows PowerShell
# source .venv/bin/activate         # macOS / Linux

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the app
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

The database, the two demo users and all 20 parking slots are created automatically on first run.

---

## 🔑 Demo Accounts

| Role | Username | Password |
| --- | --- | --- |
| Attendant | `attendant` | `attendant123` |
| Manager | `manager` | `manager123` |

---

## ⚙️ How It Works

### Login and lockout
1. The user submits a username and password.
2. `authenticate_user()` first checks whether the username is currently locked.
3. A wrong password increases the failed-attempt count stored in the `login_attempts` table.
4. On the **3rd failure** the account is locked for **15 minutes** (`LOCKOUT_MINUTES`).
5. A successful login clears the count and stores the user id, username and role in the session.

Two decorators protect the pages:
- `@login_required` – redirects anyone who is not logged in to the login page.
- `@role_required("attendant")` / `("manager")` – returns **403 Forbidden** for the wrong role, so managers cannot enter or exit vehicles.

### Slot allotment
The first free slot of the requested type is chosen with:

```sql
SELECT slot_number FROM slots
WHERE vehicle_type = ? AND vehicle_number IS NULL
ORDER BY slot_number LIMIT 1
```

The write runs inside a `BEGIN IMMEDIATE` transaction so two attendants can never receive the same slot.

### Parking charges

```python
def calculate_parking_charge(entry_time, exit_time):
    elapsed_seconds = max(0, (exit_time - entry_time).total_seconds())
    billable_hours = max(1, ceil(elapsed_seconds / 3600))
    return min(100, 20 + (billable_hours - 1) * 10)
```

| Parked for | Billable hours | Charge |
| --- | --- | --- |
| 30 minutes | 1 | Rs. 20 |
| 1 hour | 1 | Rs. 20 |
| 1 hour 10 minutes | 2 | Rs. 30 |
| 3 hours | 3 | Rs. 40 |
| 6 hours | 6 | Rs. 70 |
| 9 hours | 9 | Rs. 100 |
| 12 hours | 12 | Rs. 100 (maximum) |

### Two-step exit
1. **Calculate charge** – the attendant enters the vehicle number and exit time; the amount is shown for review.
2. **Mark as paid & exit** – the slot is freed. The attendant can also **Cancel**, and the vehicle stays parked.

An exit time earlier than the recorded entry time is rejected.

---

## 🗄 Database Design

**`users`**

| Column | Type | Notes |
| --- | --- | --- |
| id | INTEGER | Primary key |
| username | TEXT | Unique |
| password_hash | TEXT | Hashed, never plain text |
| role | TEXT | `attendant` or `manager` |

**`login_attempts`**

| Column | Type | Notes |
| --- | --- | --- |
| username | TEXT | Primary key |
| failed_attempts | INTEGER | Resets on successful login |
| locked_until | TEXT | Lock expiry time, or NULL |

**`slots`**

| Column | Type | Notes |
| --- | --- | --- |
| slot_number | TEXT | Primary key, e.g. `C01`, `B01` |
| vehicle_type | TEXT | `car` or `bike` |
| vehicle_number | TEXT | Unique; NULL means the slot is free |
| entry_time | TEXT | Set on entry, cleared on exit |

---

## 🌐 Routes

| Method | URL | Access | Purpose |
| --- | --- | --- | --- |
| GET | `/` | Public | Home page, or redirect to the dashboard if logged in |
| GET, POST | `/login` | Public | Login form |
| POST | `/logout` | Logged in | End the session |
| GET | `/attendant` | Attendant | Attendant dashboard |
| GET | `/manager` | Manager | Manager dashboard |
| POST | `/vehicles/entry` | Attendant | Record vehicle entry |
| POST | `/vehicles/exit` | Attendant | Calculate the exit charge |
| POST | `/vehicles/exit/confirm` | Attendant | Confirm payment and free the slot |
| POST | `/vehicles/exit/cancel` | Attendant | Cancel the charge review |

---

## ✅ Testing

Run the unit tests with the standard library:

```powershell
python -m unittest discover -s tests -v
```

The tests cover:
- Home page, login and dashboard access
- Login required and the 3-failure lockout
- First-free-slot allotment and duplicate vehicles
- Refusing entry when all slots of a type are full
- Manager view-only restrictions
- Exit with payment confirmation
- Charge rounding and the Rs. 100 cap

---

## 🔧 Configuration

| Environment variable | Purpose | Default |
| --- | --- | --- |
| `SECRET_KEY` | Signs the session cookie. **Set a private random value in production.** | development key |
| `PARKING_DATABASE` | Path of the SQLite database file | `instance/parking.db` |
| `FLASK_DEBUG` | Set to `1` to enable debug mode | off |

---

## 🔮 Future Improvements

- Payment history and printable receipts
- Revenue reports and charts for the manager
- Add, edit and remove users and roles from the app
- Configurable slot counts and pricing
- Deployment to a cloud server

---

## 📄 License

Created for academic purposes as part of the MCA programme at Alliance University.
