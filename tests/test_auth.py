import io
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from tests.auth_helpers import PASSWORD, registration, sign_up
from src.app import create_app
from src.auth import LEGACY_COOKIE, SESSION_COOKIE
from src.database import connect


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "auth.sqlite"
        self.app = create_app({"DATABASE": self.path, "REDIS_URL": "off", "TESTING": True})
        self.client = self.app.test_client()

    def test_sign_in_is_required_for_workflows_and_data_setup(self):
        with self.client.get("/") as page:
            self.assertIn(b'id="login-form"', page.data)
        self.assertEqual(self.client.get("/api/reports").status_code, 401)
        self.assertEqual(self.client.get("/api/reports/setup").status_code, 401)
        self.assertEqual(self.client.post("/api/reports/plan", json={"goal": "Generate sales"}).status_code, 401)
        self.assertEqual(self.client.get("/api/auth/session").status_code, 401)

        token_response = sign_up(self.client)
        self.assertIn("HttpOnly", token_response.headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", token_response.headers["Set-Cookie"])
        with self.client.get("/") as page:
            self.assertIn(b'id="intent-form"', page.data)
        profile = self.client.get("/api/auth/session").json["account"]
        self.assertEqual(profile, {"name": "Sample User", "company": "Sample Commerce", "username": "sampleuser"})
        self.assertEqual(self.client.get("/api/reports/setup").status_code, 200)

    def test_registration_validates_fields_and_links_unique_usernames(self):
        mismatch = self.client.post("/api/auth/register", json=registration(confirmPassword=PASSWORD + "2"))
        self.assertEqual((mismatch.status_code, mismatch.json["field"]), (400, "confirmPassword"))
        bad_phone = self.client.post("/api/auth/register", json=registration(phone="abc"))
        self.assertEqual((bad_phone.status_code, bad_phone.json["field"]), (400, "phone"))
        sign_up(self.client, "First_User")
        second = self.app.test_client()
        duplicate = second.post("/api/auth/register", json=registration("FIRST_user"))
        self.assertEqual((duplicate.status_code, duplicate.json["field"]), (409, "username"))
        duplicate_email = second.post("/api/auth/register", json=registration("second", email="FIRST_USER@example.test"))
        self.assertEqual((duplicate_email.status_code, duplicate_email.json["field"]), (409, "email"))
        sign_up(second, "second")
        sign_up(self.app.test_client(), "third")

        with closing(connect(self.path)) as db:
            self.assertEqual(tuple(db.execute("SELECT head_username, tail_username FROM username_list").fetchone()),
                             ("first_user", "third"))
            nodes = db.execute("""
                SELECT username, next_username FROM username_nodes ORDER BY username
            """).fetchall()
            self.assertEqual([tuple(row) for row in nodes], [
                ("first_user", "second"), ("second", "third"), ("third", None),
            ])
            account = db.execute("SELECT phone, password_hash FROM accounts WHERE email = ?", ("first_user@example.test",)).fetchone()
            self.assertEqual(account["phone"], "+919876543210")
            self.assertTrue(account["password_hash"].startswith("scrypt:"))
            self.assertNotIn(PASSWORD, account["password_hash"])
            session = self.client.get_cookie(SESSION_COOKIE).value
            self.assertIsNone(db.execute("SELECT 1 FROM login_sessions WHERE token_hash = ?", (session,)).fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM login_sessions WHERE token_hash = ?",
                                            (sha256(session.encode()).hexdigest(),)).fetchone())
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_workspace_follows_account_and_logout_revokes_only_active_session(self):
        sign_up(self.client)
        original_id = self.client.get("/api/reports").json["workspaceId"]
        sample = (b"reference,occurred_on,customer,amount_cents,status,processor_code\n"
                  b"PAY-8899,2026-11-12,Private customer,73600,paid,\n")
        imported = self.client.post("/api/reports/setup/import/payments", data={
            "file": (io.BytesIO(sample), "payments.csv"), "currency": "USD",
        }, headers={"X-Workspace-Setup": "import"})
        self.assertEqual(imported.status_code, 201)
        first_report = self.client.post("/api/reports", json={"month": "2026-11"}).json["report"]
        expired_token = self.client.get_cookie(SESSION_COOKIE).value

        restarted = create_app({"DATABASE": self.path, "REDIS_URL": "off", "TESTING": True})
        second = restarted.test_client()
        wrong = second.post("/api/auth/login", json={"username": "sampleuser", "password": "wrong"})
        self.assertEqual(wrong.status_code, 401)
        login = second.post("/api/auth/login", json={"username": "SAMPLEUSER", "password": PASSWORD})
        self.assertEqual(login.status_code, 200)
        self.assertNotEqual(second.get_cookie(SESSION_COOKIE).value, expired_token)
        self.assertEqual(second.get("/api/reports").json["workspaceId"], original_id)
        self.assertEqual(second.get("/api/reports/setup").json["counts"]["payments"], 1)
        self.assertEqual(second.get("/api/reports/library").json["reports"][0]["id"], first_report["id"])

        outsider = restarted.test_client()
        sign_up(outsider, "outsider")
        self.assertEqual(outsider.get("/api/reports/setup").json["counts"]["payments"], 0)
        self.assertEqual(outsider.get("/api/reports/library").json["reports"], [])
        self.assertEqual(outsider.get(f"/api/reports/{first_report['id']}.csv").status_code, 404)

        self.assertEqual(self.client.post("/api/auth/logout", json={}).status_code, 200)
        self.assertIsNone(self.client.get_cookie(SESSION_COOKIE))
        self.client.set_cookie(SESSION_COOKIE, expired_token)
        self.assertEqual(self.client.get("/api/reports").status_code, 401)
        self.assertEqual(second.get("/api/reports").status_code, 200)
        with closing(connect(self.path)) as db:
            db.execute("UPDATE login_sessions SET expires_at = 0")
        self.assertEqual(second.get("/api/reports").status_code, 401)

    def test_registration_transfers_its_legacy_cookie_only_once(self):
        owner = str(uuid4())
        with closing(connect(self.path)) as db:
            db.execute("INSERT INTO demo_sessions (id, role) VALUES (?, 'operator')", (owner,))
            db.execute("INSERT INTO sales_reports (id, session_id, month, paid_count, revenue_cents) VALUES (?, ?, ?, ?, ?)",
                       (str(uuid4()), owner, "2026-11", 1, 99))
        self.client.set_cookie(LEGACY_COOKIE, owner)
        self.assertEqual(self.client.get("/api/reports").status_code, 401)
        sign_up(self.client)
        self.assertIsNone(self.client.get_cookie(LEGACY_COOKIE))
        self.assertEqual(self.client.get("/api/reports").json["report"]["revenueCents"], 99)

        other = self.app.test_client()
        other.set_cookie(LEGACY_COOKIE, owner)
        sign_up(other, "other")
        self.assertIsNone(other.get("/api/reports").json["report"])

    def test_throttles_invalid_password_attempts_and_rejects_insecure_transport(self):
        sign_up(self.client)
        visitor = self.app.test_client()
        for _ in range(10):
            wrong = visitor.post("/api/auth/login", json={"username": "SAMPLEUSER", "password": "wrong"})
            self.assertEqual(wrong.status_code, 401)
        blocked = visitor.post("/api/auth/login", json={"username": "sampleuser", "password": PASSWORD})
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["Retry-After"]), 0)
        insecure = visitor.post("/api/auth/login", json={"username": "sampleuser", "password": PASSWORD},
                                base_url="http://example.test", environ_overrides={"REMOTE_ADDR": "192.0.2.45"})
        self.assertEqual(insecure.status_code, 403)
        https = visitor.post("/api/auth/register", base_url="https://example.test", json=registration("secureuser"))
        self.assertEqual(https.status_code, 201)
        self.assertIn("Secure", https.headers["Set-Cookie"])
