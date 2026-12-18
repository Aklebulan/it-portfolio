import base64
import contextlib
import io
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import app

USER_ID = "123e4567-e89b-42d3-a456-426614174000"
TASK_ID = "987e6543-e21b-42d3-a456-426614174000"
TOKEN = "mock-access-token"
TASK = {
    "id": TASK_ID,
    "title": "Practice Python",
    "created_at": "2026-12-12T09:00:00+00:00",
    "deadline": "2099-01-01T12:00:00+00:00",
    "completed_at": None,
}


class HostedHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["SUPABASE_URL"] = "https://example-project.supabase.co"
        os.environ["SUPABASE_PUBLISHABLE_KEY"] = "test-publishable-key"
        cls.server = app.Server(("127.0.0.1", 0), app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.root = "http://127.0.0.1:%d" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        os.environ.pop("SUPABASE_URL", None)
        os.environ.pop("SUPABASE_PUBLISHABLE_KEY", None)

    def setUp(self):
        self.calls = []

        def fake_upstream(method, url, headers, payload=None):
            self.calls.append((method, url, dict(headers), payload))
            if url.endswith("/auth/v1/user"):
                return 200, {"id": USER_ID, "email": "member@example.test"}
            if "/rest/v1/tasks" in url:
                if method == "GET":
                    return 200, [TASK]
                if method == "POST":
                    return 201, [{**TASK, "title": payload["title"]}]
                if method == "PATCH":
                    return 200, [{**TASK, **payload}]
                if method == "DELETE":
                    return 200, [{"id": TASK_ID}]
            raise AssertionError("Unexpected upstream request: %r %r" % (method, url))

        self.upstream_patch = patch("app.upstream", side_effect=fake_upstream)
        self.upstream_mock = self.upstream_patch.start()
        self.addCleanup(self.upstream_patch.stop)

    def request(self, path, method="GET", body=None, token=TOKEN, origin=None):
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        if body is not None:
            headers["Content-Type"] = "application/json"
        if origin is not None:
            headers["Origin"] = origin
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.root + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            status = error.code
            payload = json.loads(error.read())
            error.close()
            return status, payload

    def test_config_is_public_client_config_and_html_has_security_headers(self):
        public_vapid = "B" * 87
        with patch.dict(os.environ, {
            "VAPID_PUBLIC_KEY": public_vapid,
            "VAPID_PRIVATE_KEY": "private-key-must-not-leak",
            "SUPABASE_SERVICE_ROLE_KEY": "service-role-must-not-leak",
        }):
            status, data = self.request("/api/config", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(data["publishableKey"], "test-publishable-key")
        self.assertEqual(data["vapidPublicKey"], public_vapid)
        self.assertEqual(set(data), {"supabaseUrl", "publishableKey", "vapidPublicKey", "usernameChallengeSiteKey"})
        self.assertNotIn("private-key-must-not-leak", json.dumps(data))
        self.assertNotIn("service-role-must-not-leak", json.dumps(data))
        self.assertNotIn("service_role", json.dumps(data))
        with patch.dict(os.environ, {"VAPID_PUBLIC_KEY": "malformed"}):
            status, data = self.request("/api/config", token=None)
            self.assertEqual(status, 200)
            self.assertEqual(data["vapidPublicKey"], "")
        with urllib.request.urlopen(self.root + "/") as response:
            self.assertIn("https://example-project.supabase.co", response.headers["Content-Security-Policy"])
            self.assertEqual(response.headers["X-Frame-Options"], "DENY")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        for asset in ("/auth.css", "/app-auth.js", "/app.js", "/app-settings.js", "/app-render.js"):
            with urllib.request.urlopen(self.root + asset) as response:
                self.assertEqual(response.status, 200, asset)
                self.assertGreater(len(response.read()), 0, asset)

    def test_news_proxy_endpoint_is_removed(self):
        status, data = self.request("/api/world/news", token=None)
        self.assertEqual(status, 404)
        self.assertEqual(data["error"], "Not found.")
        self.assertEqual(self.upstream_mock.call_count, 0)

    def test_unknown_request_query_is_not_written_to_access_logs(self):
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            status, _ = self.request("/not-a-route?token=do-not-log", token=None)
        self.assertEqual(status, 404)
        self.assertNotIn("do-not-log", captured.getvalue())

    def test_anonymous_task_access_is_rejected_before_upstream(self):
        status, data = self.request("/api/tasks", token=None)
        self.assertEqual(status, 401)
        self.assertEqual(data["error"], "Please sign in to continue.")
        self.assertEqual(self.upstream_mock.call_count, 0)

    def test_get_forwards_same_verified_user_token_to_rls_database(self):
        status, data = self.request("/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(data["tasks"], [TASK])
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(self.calls[0][1].endswith("/auth/v1/user"))
        self.assertTrue(self.calls[1][1].endswith("/rest/v1/tasks?select=" + app.TASK_FIELDS + "&order=created_at.desc"))
        self.assertEqual(self.calls[0][2]["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(self.calls[1][2]["Authorization"], "Bearer " + TOKEN)

    def test_create_uses_verified_owner_not_client_supplied_owner(self):
        deadline = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        status, data = self.request("/api/tasks", "POST", {"title": " New task ", "deadline": deadline, "user_id": "attacker-id"}, origin=self.root + "/")
        self.assertEqual(status, 201)
        self.assertEqual(data["task"]["title"], "New task")
        db_call = self.calls[-1]
        self.assertEqual(db_call[0], "POST")
        self.assertEqual(db_call[3]["user_id"], USER_ID)
        self.assertNotEqual(db_call[3]["user_id"], "attacker-id")
        self.assertEqual(db_call[2]["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(db_call[2]["Prefer"], "return=representation")

    def test_update_and_delete_are_user_jwt_scoped_and_return_expected(self):
        status, updated = self.request("/api/tasks/" + TASK_ID, "PATCH", {"completed": True})
        self.assertEqual(status, 200)
        self.assertIsNotNone(updated["task"]["completed_at"])
        self.assertIn("id=eq." + TASK_ID, self.calls[-1][1])
        self.assertEqual(self.calls[-1][2]["Authorization"], "Bearer " + TOKEN)
        status, deleted = self.request("/api/tasks/" + TASK_ID, "DELETE", {})
        self.assertEqual(status, 200)
        self.assertEqual(deleted, {"deleted": True})
        self.assertIn("id=eq." + TASK_ID, self.calls[-1][1])
        self.assertEqual(self.calls[-1][2]["Authorization"], "Bearer " + TOKEN)

    def test_origin_mismatch_and_invalid_inputs_are_rejected(self):
        status, _ = self.request("/api/tasks", "POST", {"title": "x", "deadline": "2099-01-01T00:00:00Z"}, origin="https://evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(self.calls, [])
        status, data = self.request("/api/tasks", "POST", {"title": "  ", "deadline": "2099-01-01T00:00:00Z"})
        self.assertEqual(status, 400)
        self.assertIn("Task name", data["error"])
        self.assertEqual(len(self.calls), 1)  # auth verified, no database write

    def test_invalid_uuid_route_does_not_touch_auth_or_database(self):
        status, _ = self.request("/api/tasks/not-a-uuid", "PATCH", {"completed": True})
        self.assertEqual(status, 404)
        self.assertEqual(self.calls, [])

    def test_expired_or_invalid_auth_session_returns_401(self):
        self.upstream_mock.side_effect = [(401, {"message": "invalid token"})]
        status, data = self.request("/api/tasks")
        self.assertEqual(status, 401)
        self.assertIn("session", data["error"].lower())
        self.assertEqual(self.upstream_mock.call_count, 1)

    def test_secret_supabase_keys_fail_closed(self):
        with patch.dict(os.environ, {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": "sb_secret_do_not_expose"}):
            with self.assertRaises(app.ApiError):
                app.config()
        payload = base64.urlsafe_b64encode(json.dumps({"role": "service_role"}).encode()).decode().rstrip("=")
        legacy_secret = "eyJhbGciOiJIUzI1NiJ9." + payload + ".signature"
        with patch.dict(os.environ, {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_PUBLISHABLE_KEY": legacy_secret}):
            with self.assertRaises(app.ApiError):
                app.config()


if __name__ == "__main__":
    unittest.main()
