import os
import tempfile
import unittest
from datetime import datetime, timedelta

from app import calculate_parking_charge, create_app
from werkzeug.security import generate_password_hash


class ParkingAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.database_path = os.path.join(self.temp_directory.name, "test.db")
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE": self.database_path,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_directory.cleanup()

    def login(self, username="attendant", password="attendant123"):
        return self.client.post(
            "/login", data={"username": username, "password": password}
        )

    def test_home_page_offers_login_and_login_opens_dashboard(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"M5 Mall Parking System", response.data)
        self.assertIn(b"Login to your account", response.data)
        self.assertIn(b'href="/login"', response.data)
        self.assertEqual(self.client.get("/register").status_code, 404)

        login_page = self.client.get("/login")
        self.assertIn(b"Back to home", login_page.data)
        self.assertIn(b'href="/"', login_page.data)

        self.login()
        dashboard = self.client.get("/", follow_redirects=True)
        self.assertIn(b"Parking overview", dashboard.data)

    def test_login_required_and_three_failures_lock_account(self):
        self.assertEqual(self.client.get("/attendant").status_code, 302)
        with self.app.app_context():
            from app import get_database

            get_database().execute(
                """
                INSERT INTO users (username, password_hash, role)
                VALUES (?, ?, 'attendant')
                """,
                ("previous_signup", generate_password_hash("securepass123")),
            )
            get_database().commit()
        disabled_account = self.client.post(
            "/login",
            data={"username": "previous_signup", "password": "securepass123"},
            follow_redirects=True,
        )
        self.assertIn(b"Incorrect username or password", disabled_account.data)

        for _ in range(3):
            response = self.login(password="incorrect")
        self.assertIn(b"Try again after 15 minutes", response.data)
        self.assertIn(b"Too many failed attempts", self.client.post(
            "/login",
            data={"username": "attendant", "password": "attendant123"},
        ).data)

    def test_entry_allocates_first_slot_and_prevents_duplicates(self):
        self.login()
        response = self.client.post(
            "/vehicles/entry",
            data={"vehicle_number": "gj01ab1234", "vehicle_type": "car"},
            follow_redirects=True,
        )
        self.assertIn(b"parked in slot C01", response.data)
        duplicate = self.client.post(
            "/vehicles/entry",
            data={"vehicle_number": "GJ01AB1234", "vehicle_type": "bike"},
            follow_redirects=True,
        )
        self.assertIn(b"is already parked", duplicate.data)

    def test_full_vehicle_type_refuses_entry(self):
        self.login()
        for number in range(1, 11):
            response = self.client.post(
                "/vehicles/entry",
                data={"vehicle_number": f"CAR{number}", "vehicle_type": "car"},
            )
            self.assertEqual(response.status_code, 302)
        response = self.client.post(
            "/vehicles/entry",
            data={"vehicle_number": "CAR11", "vehicle_type": "car"},
            follow_redirects=True,
        )
        self.assertIn(b"No free car slots", response.data)

    def test_manager_can_view_but_cannot_manage_vehicles(self):
        self.login()
        self.client.post(
            "/vehicles/entry",
            data={"vehicle_number": "TEST123", "vehicle_type": "bike"},
        )
        self.client.post("/logout")
        self.assertEqual(self.client.get("/manager").status_code, 302)
        self.login("manager", "manager123")
        page = self.client.get("/manager")
        self.assertIn(b"TEST123", page.data)
        self.assertEqual(
            self.client.post(
                "/vehicles/entry",
                data={"vehicle_number": "TEST456", "vehicle_type": "bike"},
            ).status_code,
            403,
        )

    def test_exit_requires_payment_confirmation_after_charge_preview(self):
        self.login()
        self.client.post(
            "/vehicles/entry",
            data={"vehicle_number": "EXIT123", "vehicle_type": "bike"},
        )
        exit_time = datetime.now().replace(second=0, microsecond=0)
        with self.app.app_context():
            from app import get_database

            get_database().execute(
                "UPDATE slots SET entry_time = ? WHERE vehicle_number = ?",
                (
                    (exit_time - timedelta(hours=2, minutes=1)).isoformat(
                        timespec="seconds"
                    ),
                    "EXIT123",
                ),
            )
            get_database().commit()
        response = self.client.post(
            "/vehicles/exit",
            data={
                "vehicle_number": "EXIT123",
                "exit_time": exit_time.strftime("%Y-%m-%dT%H:%M"),
            },
            follow_redirects=True,
        )
        self.assertIn(b"Charge calculated", response.data)
        self.assertIn(b"Rs. 40", response.data)
        with self.app.app_context():
            from app import get_database

            slot = get_database().execute(
                "SELECT vehicle_number FROM slots WHERE vehicle_number = ?",
                ("EXIT123",),
            ).fetchone()
        self.assertIsNotNone(slot)

        cancelled = self.client.post(
            "/vehicles/exit/cancel", follow_redirects=True
        )
        self.assertIn(b"vehicle remains parked", cancelled.data)
        with self.app.app_context():
            slot = get_database().execute(
                "SELECT vehicle_number FROM slots WHERE vehicle_number = ?",
                ("EXIT123",),
            ).fetchone()
        self.assertIsNotNone(slot)

        self.client.post(
            "/vehicles/exit",
            data={
                "vehicle_number": "EXIT123",
                "exit_time": exit_time.strftime("%Y-%m-%dT%H:%M"),
            },
        )
        response = self.client.post(
            "/vehicles/exit/confirm", follow_redirects=True
        )
        self.assertIn(b"Payment of Rs. 40 confirmed", response.data)
        self.assertIn(b"EXIT123 exited slot", response.data)
        repeat_exit = self.client.post(
            "/vehicles/exit",
            data={
                "vehicle_number": "EXIT123",
                "exit_time": datetime.now().strftime("%Y-%m-%dT%H:%M"),
            },
            follow_redirects=True,
        )
        self.assertIn(b"EXIT123 is not currently parked", repeat_exit.data)

    def test_charge_rounds_up_and_caps_at_one_hundred(self):
        start = datetime(2026, 1, 1, 10, 0)
        self.assertEqual(calculate_parking_charge(start, start + timedelta(minutes=1)), 20)
        self.assertEqual(calculate_parking_charge(start, start + timedelta(hours=1)), 20)
        self.assertEqual(
            calculate_parking_charge(start, start + timedelta(hours=1, seconds=1)),
            30,
        )
        self.assertEqual(calculate_parking_charge(start, start + timedelta(hours=20)), 100)

if __name__ == "__main__":
    unittest.main()
