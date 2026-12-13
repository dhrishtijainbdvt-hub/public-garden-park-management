import logging
import os
import tempfile
import unittest
from unittest.mock import patch

TEST_DIRECTORY = tempfile.mkdtemp(prefix="davangere-park-tests-")
os.environ["DATABASE_PATH"] = os.path.join(TEST_DIRECTORY, "test.db")
os.environ["ADMIN_PASSWORD"] = "Test-Admin-Passphrase-2026!"
os.environ["SECRET_KEY"] = "test-only-secret-key"
os.environ["APP_ENV"] = "test"

import app as app_module  # noqa: E402
from app import (  # noqa: E402
    _DatabaseUrlRedactionFilter,
    PostgresConnection,
    app,
    get_collection,
    normalize_neon_database_url,
    resolve_database_path,
    resolve_secret_key,
)


JPEG_DATA_URL = "data:image/jpeg;base64,/9j/"


class ParkManagementApiTests(unittest.TestCase):
    def test_neon_pooled_url_is_preserved(self):
        pooled_url = (
            "postgresql://app:secret@ep-example-pooler.c-5.ap-southeast-1."
            "aws.neon.tech:5432/neondb?sslmode=require"
        )

        self.assertEqual(normalize_neon_database_url(pooled_url), pooled_url)

    def test_neon_direct_url_uses_pooler_and_non_neon_url_is_unchanged(self):
        direct_url = (
            "postgresql://app:secret@ep-example.c-5.aws.neon.tech:5432/"
            "neondb?sslmode=require"
        )
        pooled_url = (
            "postgresql://app:secret@ep-example-pooler.c-5.aws.neon.tech:5432/"
            "neondb?sslmode=require"
        )
        other_url = "postgresql://app:secret@db.example.com/neondb"

        self.assertEqual(normalize_neon_database_url(direct_url), pooled_url)
        self.assertEqual(normalize_neon_database_url(other_url), other_url)

    def test_postgres_connection_translates_sqlite_placeholders_and_write_lock(self):
        class FakeConnection:
            def __init__(self):
                self.calls = []

            def execute(self, statement, parameters=()):
                self.calls.append((statement, parameters))

        raw_connection = FakeConnection()
        connection = PostgresConnection(raw_connection)

        connection.execute("SELECT value FROM store WHERE key = ?", ("complaints",))
        connection.execute("BEGIN IMMEDIATE")

        self.assertEqual(
            raw_connection.calls[0],
            ("SELECT value FROM store WHERE key = %s", ("complaints",)),
        )
        self.assertEqual(
            raw_connection.calls[1],
            ("SELECT pg_advisory_xact_lock(%s)", (735834612345,)),
        )

    def test_postgres_pool_checks_connections_when_borrowed(self):
        with (
            patch("app.DATABASE_URL", "postgresql://app:secret@db.example.com/neondb"),
            patch("app._postgres_pool", None),
            patch("psycopg_pool.ConnectionPool") as pool_type,
        ):
            pool = object()
            pool_type.return_value = pool

            self.assertIs(app_module.get_postgres_pool(), pool)
            self.assertIs(
                pool_type.call_args.kwargs["check"],
                pool_type.check_connection,
            )

    def test_postgres_pool_timeout_logs_only_safe_connection_details(self):
        from psycopg_pool import PoolTimeout

        class FailingPool:
            def getconn(self):
                raise PoolTimeout("checkout timed out")

            def get_stats(self):
                return {"pool_size": 0, "requests_waiting": 1}

        database_url = "postgresql://app:secret@db.example.com/neondb"
        with (
            patch("app.DATABASE_URL", database_url),
            patch("app.get_postgres_pool", return_value=FailingPool()),
            self.assertLogs(app_module.app.logger, level="ERROR") as captured,
        ):
            with self.assertRaises(PoolTimeout):
                app_module.connect_postgres()

        self.assertIn("host=db.example.com", captured.output[0])
        self.assertIn("'pool_size': 0", captured.output[0])
        self.assertNotIn("secret", captured.output[0])

    def test_database_url_redaction_filter_hides_credentials(self):
        record = logging.LogRecord(
            "psycopg.pool",
            logging.INFO,
            "",
            0,
            "connection failed for %s",
            ("postgresql://app:secret@db.example.com/neondb?password=other",),
            None,
        )

        self.assertTrue(_DatabaseUrlRedactionFilter().filter(record))
        self.assertNotIn("secret", record.getMessage())
        self.assertNotIn("other", record.getMessage())
        self.assertIn("db.example.com", record.getMessage())

    def test_request_scoped_postgres_connection_closes_only_at_request_end(self):
        class FakeConnection:
            closed = False

            def close(self):
                self.closed = True

        raw_connection = FakeConnection()
        connection = PostgresConnection(raw_connection, request_scoped=True)

        connection.close()
        self.assertFalse(raw_connection.closed)

        connection.close_at_request_end()
        self.assertTrue(raw_connection.closed)

    def test_request_scoped_pooled_connection_returns_to_pool_once(self):
        class FakePool:
            def __init__(self):
                self.returned = []

            def putconn(self, connection):
                self.returned.append(connection)

        class FakeConnection:
            closed = False

            def close(self):
                self.closed = True

        pool = FakePool()
        raw_connection = FakeConnection()
        connection = PostgresConnection(
            raw_connection, pool=pool, request_scoped=True
        )

        connection.close()
        self.assertEqual(pool.returned, [])
        self.assertFalse(raw_connection.closed)

        connection.close_at_request_end()
        connection.close_at_request_end()
        self.assertEqual(pool.returned, [raw_connection])
        self.assertFalse(raw_connection.closed)

    def test_production_requires_explicit_persistent_database_path(self):
        with self.assertRaisesRegex(RuntimeError, "DATABASE_PATH"):
            resolve_database_path(None, "production", TEST_DIRECTORY)
        with self.assertRaisesRegex(RuntimeError, "DATABASE_PATH"):
            resolve_database_path("data.db", "production", TEST_DIRECTORY)
        with self.assertRaisesRegex(RuntimeError, "DATABASE_PATH"):
            resolve_database_path(None, "development", TEST_DIRECTORY, on_render=True)
        self.assertEqual(
            resolve_database_path(
                os.path.join(TEST_DIRECTORY, "persistent.db"),
                "production",
                TEST_DIRECTORY,
            ),
            os.path.join(TEST_DIRECTORY, "persistent.db"),
        )
        self.assertEqual(
            resolve_database_path(None, "development", TEST_DIRECTORY),
            os.path.join(TEST_DIRECTORY, "data.db"),
        )

    def test_production_requires_stable_session_secret_on_render(self):
        with self.assertRaisesRegex(RuntimeError, "SECRET_KEY"):
            resolve_secret_key(None, "development", on_render=True)
        with self.assertRaisesRegex(RuntimeError, "SECRET_KEY"):
            resolve_secret_key("", "production")
        self.assertEqual(
            resolve_secret_key("configured-key", "development", on_render=True),
            "configured-key",
        )

    @classmethod
    def tearDownClass(cls):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(os.environ["DATABASE_PATH"] + suffix)
            except FileNotFoundError:
                pass
        os.rmdir(TEST_DIRECTORY)

    def setUp(self):
        app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        self.client = app.test_client()
        self.csrf = self.client.get("/api/session").get_json()["csrf_token"]

    def tearDown(self):
        from app import set_collection

        for key in ("complaints", "technicians", "suggestions", "extra_parks"):
            set_collection(key, [])

    def post(self, path, body, csrf=None):
        return self.client.post(
            path,
            json=body,
            headers={"X-CSRF-Token": csrf if csrf is not None else self.csrf},
        )

    def login_admin(self):
        response = self.post("/api/login/admin", {"password": os.environ["ADMIN_PASSWORD"]})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.csrf = response.get_json()["csrf_token"]

    def create_report(self, photo_consent=False):
        response = self.post("/api/complaints/new", {
            "citizen_name": "Public User",
            "citizen_phone": "9876543210",
            "park_id": 1,
            "park_en": "Visvesvaraya Park",
            "park_kn": "ವಿಶ್ವೇಶ್ವರಯ್ಯ ಉದ್ಯಾನ",
            "issue_type": "issue_bench",
            "priority": "medium",
            "description": "Broken bench",
            "photo_before": JPEG_DATA_URL,
            "photo_consent": photo_consent,
        })
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["id"]

    def test_private_dashboard_data_requires_a_server_session(self):
        self.assertEqual(self.client.get("/api/complaints").status_code, 401)
        self.assertEqual(self.client.get("/api/technicians").status_code, 401)
        self.assertEqual(self.client.get("/api/suggestions").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/dashboard").status_code, 401)
        self.assertEqual(self.post("/api/admin-password", {"value": "attacker"}).status_code, 401)
        self.assertEqual(self.client.get("/app.py").status_code, 404)
        self.assertEqual(self.client.get("/tests/test_app.py").status_code, 404)
        self.assertEqual(self.client.get("/api/admin-password").status_code, 404)

    def test_admin_dashboard_returns_all_data_in_one_authenticated_request(self):
        self.login_admin()

        response = self.client.get("/api/admin/dashboard")

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(
            set(response.get_json()),
            {"complaints", "technicians", "suggestions", "extra_parks"},
        )

    def test_admin_dashboard_never_exposes_technician_password_hashes(self):
        from app import set_collection

        self.login_admin()
        set_collection("technicians", [{
            "id": 7,
            "name": "Park Technician",
            "username": "park-tech",
            "password_hash": "scrypt:32768:8:1$private-hash",
        }])

        response = self.client.get("/api/admin/dashboard")

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(
            response.get_json()["technicians"],
            [{"id": 7, "name": "Park Technician", "username": "park-tech"}],
        )

    def test_report_validation_tracking_and_private_fields(self):
        invalid = self.post("/api/complaints/new", {
            "citizen_name": "A",
            "citizen_phone": "bad",
            "park_id": 1,
            "issue_type": "issue_bench",
            "priority": "medium",
            "description": "Issue",
            "photo_before": JPEG_DATA_URL,
        })
        self.assertEqual(invalid.status_code, 400)
        invalid_park = self.post("/api/complaints/new", {
            "citizen_name": "A",
            "citizen_phone": "9876543210",
            "park_id": 9999,
            "park_en": "Fake Park",
            "park_kn": "ಉದ್ಯಾನ",
            "issue_type": "issue_bench",
            "priority": "medium",
            "description": "Issue",
            "photo_before": JPEG_DATA_URL,
        })
        self.assertEqual(invalid_park.status_code, 400)

        complaint_id = self.create_report()
        wrong_phone = self.post("/api/track", {"id": complaint_id, "phone": "0000000000"})
        self.assertEqual(wrong_phone.status_code, 404)

        tracked = self.post("/api/track", {
            "id": complaint_id,
            "phone": "+91 9876543210",
        })
        self.assertEqual(tracked.status_code, 200)
        self.assertNotIn("citizen_name", tracked.get_json())
        self.assertNotIn("citizen_phone", tracked.get_json())

    def test_admin_and_technician_sessions_limit_permissions(self):
        complaint_id = self.create_report(photo_consent=True)
        self.login_admin()
        created = self.post("/api/technicians", [{
            "id": 1, "name": "Park Technician", "username": "park-tech",
            "password": "Technician-Password-42", "park_id": 1,
        }])
        self.assertEqual(created.status_code, 200, created.get_json())
        self.assertNotIn("password_hash", self.client.get("/api/technicians").get_json()[0])

        complaints = self.client.get("/api/complaints").get_json()
        complaints[0]["status"] = "assigned"
        complaints[0]["technician_id"] = 1
        self.assertEqual(self.client.put(
            "/api/complaints",
            json=complaints,
            headers={"X-CSRF-Token": self.csrf},
        ).status_code, 200)

        logout = self.post("/api/logout", {})
        self.csrf = logout.get_json()["csrf_token"]
        self.assertEqual(self.client.get("/api/complaints").status_code, 401)
        login = self.post("/api/login/technician", {
            "username": "park-tech", "password": "Technician-Password-42",
        })
        self.assertEqual(login.status_code, 200, login.get_json())
        self.csrf = login.get_json()["csrf_token"]
        assigned = self.client.get("/api/complaints").get_json()
        self.assertEqual(len(assigned), 1)
        self.assertNotIn("citizen_phone", assigned[0])
        assigned[0]["status"] = "verified"
        self.post("/api/complaints", assigned)
        self.assertEqual(get_collection("complaints")[0]["status"], "assigned")

        assigned[0]["status"] = "progress"
        self.assertEqual(self.post("/api/complaints", assigned).status_code, 200)
        assigned[0]["status"] = "resolved"
        assigned[0]["photo_after"] = JPEG_DATA_URL
        assigned[0]["repair_notes"] = "Bench repaired"
        self.assertEqual(self.post("/api/complaints", assigned).status_code, 200)
        self.assertEqual(get_collection("complaints")[0]["status"], "resolved")

        gallery = self.client.get("/api/gallery").get_json()
        self.assertEqual(len(gallery), 1)
        self.assertNotIn("citizen_phone", gallery[0])
        self.assertEqual(gallery[0]["id"], complaint_id)

    def test_mutations_require_csrf(self):
        response = self.client.post("/api/complaints/new", json={})
        self.assertEqual(response.status_code, 403)

    def test_suggestions_are_validated_and_private_until_municipality_review(self):
        response = self.post("/api/suggestions", {
            "park_id": 1,
            "park_en": "Visvesvaraya Park",
            "park_kn": "ಉದ್ಯಾನ",
            "category": "sug_seating",
            "suggestion": "<script>alert(1)</script>Add a shaded bench",
        })
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(self.client.get("/api/suggestions").status_code, 401)
        self.login_admin()
        suggestions = self.client.get("/api/suggestions").get_json()
        self.assertEqual(len(suggestions), 1)
        self.assertNotIn("<script>", suggestions[0]["text"])

    def test_feedback_requires_matching_ticket_and_verified_status(self):
        complaint_id = self.create_report()
        response = self.post("/api/feedback", {
            "id": complaint_id, "phone": "9876543210", "rating": 5, "comment": "Great",
        })
        self.assertEqual(response.status_code, 409)

        self.login_admin()
        complaints = self.client.get("/api/complaints").get_json()
        complaints[0]["status"] = "verified"
        complaints[0]["photo_after"] = JPEG_DATA_URL
        updated = self.client.put(
            "/api/complaints",
            json=complaints,
            headers={"X-CSRF-Token": self.csrf},
        )
        self.assertEqual(updated.status_code, 200)
        feedback = self.post("/api/feedback", {
            "id": complaint_id,
            "phone": "9876543210",
            "rating": 5,
            "comment": "<script>alert(1)</script>",
        })
        self.assertEqual(feedback.status_code, 200)
        tracked = self.post("/api/track", {"id": complaint_id, "phone": "9876543210"})
        self.assertNotIn("<script>", tracked.get_json()["feedback_comment"])
        self.assertEqual(self.client.get("/api/gallery").get_json(), [])

    def test_municipality_cancellation_requires_reason_and_is_visible_in_tracking(self):
        complaint_id = self.create_report()
        self.assertEqual(
            self.post(
                f"/api/complaints/{complaint_id}/cancel",
                {"reason": "Incorrect issue category"},
            ).status_code,
            401,
        )

        self.login_admin()
        attempted_direct_cancel = self.client.get("/api/complaints").get_json()
        attempted_direct_cancel[0]["status"] = "cancelled"
        self.assertEqual(self.client.put(
            "/api/complaints",
            json=attempted_direct_cancel,
            headers={"X-CSRF-Token": self.csrf},
        ).status_code, 200)
        self.assertEqual(get_collection("complaints")[0]["status"], "pending")

        assigned = self.client.get("/api/complaints").get_json()
        assigned[0]["status"] = "assigned"
        assigned[0]["technician_id"] = 7
        self.assertEqual(self.client.put(
            "/api/complaints",
            json=assigned,
            headers={"X-CSRF-Token": self.csrf},
        ).status_code, 200)

        missing_reason = self.post(
            f"/api/complaints/{complaint_id}/cancel", {"reason": "  "}
        )
        self.assertEqual(missing_reason.status_code, 400)

        cancelled = self.post(
            f"/api/complaints/{complaint_id}/cancel",
            {"reason": "Incorrect issue category"},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.get_json())

        complaint = get_collection("complaints")[0]
        self.assertEqual(complaint["status"], "cancelled")
        self.assertIsNone(complaint["technician_id"])
        self.assertNotIn(
            complaint_id,
            [item["id"] for item in self.client.get("/api/complaints").get_json()
             if item["technician_id"] == 7],
        )
        self.assertEqual(complaint["cancellation_reason"], "Incorrect issue category")
        self.assertEqual(complaint["history"][-1]["key"], "hist_cancelled")

        tracked = self.post("/api/track", {
            "id": complaint_id,
            "phone": "9876543210",
        })
        self.assertEqual(tracked.status_code, 200)
        self.assertEqual(tracked.get_json()["status"], "cancelled")
        self.assertEqual(
            tracked.get_json()["cancellation_reason"],
            "Incorrect issue category",
        )

        duplicate = self.post(
            f"/api/complaints/{complaint_id}/cancel",
            {"reason": "Another reason"},
        )
        self.assertEqual(duplicate.status_code, 409)

        stale = self.client.get("/api/complaints").get_json()
        stale[0]["status"] = "pending"
        self.assertEqual(self.client.put(
            "/api/complaints",
            json=stale,
            headers={"X-CSRF-Token": self.csrf},
        ).status_code, 200)
        self.assertEqual(get_collection("complaints")[0]["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
