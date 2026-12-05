"""AIDA local smoke tests.

Run after installing requirements:
    python self_test.py

The tests use a temporary SQLite database and upload directory so the
production data is not modified.
"""
import os
import tempfile
import unittest

BASE = os.path.dirname(os.path.abspath(__file__))
_tmp = tempfile.TemporaryDirectory()
os.environ["AIDA_DB_PATH"] = os.path.join(_tmp.name, "test.db")
os.environ["AIDA_UPLOAD_FOLDER"] = os.path.join(_tmp.name, "uploads")
os.environ["FLASK_SECRET_KEY"] = "test-only-secret-change-me"
os.environ["JUDGE_USERNAME"] = "testjudge"
os.environ["JUDGE_PASSWORD"] = "Strong-Test-Judge-123!"
os.environ["GROQ_API_KEY"] = ""
os.environ["ADMIN_USERNAME"] = ""
os.environ["ADMIN_PASSWORD"] = ""

import app as aida_app


class AIDASmokeTests(unittest.TestCase):
    def setUp(self):
        with aida_app.sqlite3.connect(aida_app.DB_PATH) as conn:
            conn.execute("DELETE FROM users WHERE email=?", ("smoke@example.com",))
        aida_app.export_users_excel()
        self.client = aida_app.app.test_client()
        self.client.get("/api/csrf")

    def csrf(self):
        with self.client.session_transaction() as sess:
            return sess["_aida_csrf_token"]

    def post(self, url, **kwargs):
        headers = kwargs.pop("headers", {})
        headers["X-CSRFToken"] = self.csrf()
        return self.client.post(url, headers=headers, **kwargs)

    def test_register_and_duplicate(self):
        form = {
            "full_name": "Smoke User",
            "email": "smoke@example.com",
            "password": "Strong-Smoke-123!",
            "confirm_password": "Strong-Smoke-123!",
            "csrf": self.csrf(),
        }
        response = self.client.post("/public/register", data=form)
        self.assertEqual(response.status_code, 302)
        response = self.client.post("/public/register", data=form)
        self.assertEqual(response.status_code, 409)

    def login_public(self):
        form = {
            "email": "smoke@example.com",
            "password": "Strong-Smoke-123!",
            "csrf": self.csrf(),
        }
        response = self.client.post("/public/login", data=form)
        self.assertEqual(response.status_code, 302)

    def test_login_and_dataset_first_chat(self):
        self.test_register_and_duplicate()
        self.login_public()
        response = self.post(
            "/api/public/chat",
            json={
                "message": "What is Section 29 of the Aadhaar Act about?",
                "language": "en",
            },
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertEqual(data["source_type"], "dataset")
        self.assertEqual(data["dataset_used"], "Indian_Laws.xlsx")

    def test_public_cannot_access_judge_api(self):
        self.test_register_and_duplicate()
        self.login_public()
        response = self.client.get("/api/sessions")
        self.assertEqual(response.status_code, 403)

    def test_invalid_login_is_generic(self):
        response = self.client.post(
            "/public/login",
            data={"email": "does-not-exist@example.com", "password": "Wrong-Password-123!", "csrf": self.csrf()},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("Invalid email or password", response.get_data(as_text=True))

    def test_no_plaintext_password_column_value(self):
        with aida_app.sqlite3.connect(aida_app.DB_PATH) as conn:
            row = conn.execute(
                "SELECT password,password_hash FROM users WHERE email=?",
                ("smoke@example.com",),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertIsNone(row[0])
        self.assertTrue(row[1])

    def test_users_excel_has_no_password_columns(self):
        path = os.path.join(os.path.dirname(aida_app.DB_PATH), "users.xlsx")
        self.assertTrue(os.path.exists(path))
        import openpyxl
        ws = openpyxl.load_workbook(path, read_only=True).active
        headers = [c.value for c in next(ws.iter_rows(max_row=1))]
        self.assertNotIn("password", [str(h).lower() for h in headers])
        self.assertNotIn("password_hash", [str(h).lower() for h in headers])


if __name__ == "__main__":
    unittest.main(verbosity=2)
