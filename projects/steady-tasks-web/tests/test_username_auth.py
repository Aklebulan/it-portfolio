import base64
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import patch

import app

USER_ID = "123e4567-e89b-42d3-a456-426614174000"
TOKEN = "mock-verified-token"
PRIVATE_EMAIL = "private.member@example.test"

def service_jwt():
    segment = base64.urlsafe_b64encode(json.dumps({"role": "service_role"}).encode()).decode().rstrip("=")
    return "eyJhbGciOiJIUzI1NiJ9." + segment + ".test-signature"


class UsernameAuthHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["SUPABASE_URL"] = "https://username-test.supabase.co"
        os.environ["SUPABASE_PUBLISHABLE_KEY"] = "mock-publishable-key"
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = service_jwt()
        os.environ["LOGIN_CLIENT_IP_MODE"] = "socket"
        cls.server = app.Server(("127.0.0.1", 0), app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.root = "http://127.0.0.1:%d" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        for key in ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SERVICE_ROLE_KEY", "LOGIN_CLIENT_IP_MODE"):
            os.environ.pop(key, None)

    def setUp(self):
        self.calls = []
        self.user = {"id": USER_ID, "email": PRIVATE_EMAIL, "email_confirmed_at": "2026-12-01T00:00:00Z"}

        def fake_upstream(method, url, headers, payload=None):
            self.calls.append((method, url, dict(headers), payload))
            if url.endswith("/auth/v1/user"):
                return 200, self.user
            if "/rest/v1/account_usernames?select=username" in url:
                return 200, []
            if url.endswith("/rest/v1/rpc/claim_account_username"):
                return 200, "Trent_One"
            if "/rest/v1/account_usernames?select=user_id" in url:
                return (200, [{"user_id": USER_ID}]) if "username_key=eq.trent_one" in url else (200, [])
            if url.endswith("/auth/v1/admin/users/" + USER_ID):
                return 200, {"user": self.user}
            if url.endswith("/auth/v1/admin/users/" + app.UNKNOWN_USERNAME_USER_ID):
                return 404, {}
            if "/auth/v1/token?grant_type=password" in url:
                if payload == {"email": PRIVATE_EMAIL, "password": "correct horse"}:
                    return 200, {"access_token": "jwt-with-email-claim-opaque-here", "refresh_token": "refresh", "user": {"id": USER_ID, "email": PRIVATE_EMAIL}}
                return 400, {"message": "invalid credentials"}
            raise AssertionError("Unexpected upstream: %s %s" % (method, url))

        self.distributed_limiter = app.distributed_login_rate_limited
        self.patch = patch("app.upstream", side_effect=fake_upstream)
        self.mock = self.patch.start()
        self.addCleanup(self.patch.stop)
        self.rate_limit_patch = patch("app.distributed_login_rate_limited", return_value=False)
        self.rate_limit_mock = self.rate_limit_patch.start()
        self.addCleanup(self.rate_limit_patch.stop)
        self.challenge_patch = patch("app.verify_username_challenge", return_value=True)
        self.challenge_mock = self.challenge_patch.start()
        self.addCleanup(self.challenge_patch.stop)
        # These endpoint tests isolate the verified-only auth contract. The
        # readiness prerequisite matrix is covered separately in
        # test_username_readiness.py.
        self.feature_patch = patch("app.username_feature_config", return_value=(
            "https://username-test.supabase.co", "mock-publishable-key", service_jwt()))
        self.feature_mock = self.feature_patch.start()
        self.addCleanup(self.feature_patch.stop)

    def request(self, path, method="GET", body=None, token=TOKEN, extra_headers=None):
        headers = {}
        if token:
            headers["Authorization"] = "Bearer " + token
        if body is not None:
            headers["Content-Type"] = "application/json"
        headers.update(extra_headers or {})
        req = urllib.request.Request(self.root + path, data=None if body is None else json.dumps(body).encode(), headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_username_status_requires_verified_session_and_reports_legacy_accounts(self):
        status, data = self.request("/api/auth/username")
        self.assertEqual((status, data), (200, {"username": None}))
        self.assertEqual(self.calls[0][2]["Authorization"], "Bearer " + TOKEN)
        self.assertIn("user_id=eq." + USER_ID, self.calls[1][1])
        self.calls.clear()
        self.user = {"id": USER_ID, "email": PRIVATE_EMAIL, "email_confirmed_at": None}
        status, data = self.request("/api/auth/username")
        self.assertEqual(status, 403)
        self.assertEqual(len(self.calls), 1)

    def test_claim_uses_authenticated_rpc_and_never_accepts_client_identity(self):
        status, data = self.request("/api/auth/username", "POST", {"username": "Trent_One", "user_id": "attacker"})
        self.assertEqual((status, data), (200, {"username": "Trent_One"}))
        rpc = self.calls[-1]
        self.assertTrue(rpc[1].endswith("/rest/v1/rpc/claim_account_username"))
        self.assertEqual(rpc[3], {"requested_username": "Trent_One"})
        self.assertEqual(rpc[2]["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(self.request("/api/auth/username", "POST", {"username": "bad name"})[0], 400)

    def test_claim_rejects_success_without_matching_rpc_result(self):
        for result in (None, {}, [], "someone_else", "trent_one"):
            with self.subTest(result=result):
                self.mock.side_effect = [(200, self.user), (200, result)]
                status, data = self.request("/api/auth/username", "POST", {"username": "Trent_One"})
                self.assertEqual(status, 503)
                self.assertNotIn("username", data)
                self.assertIn("Refresh", data["error"])

    def test_invalid_challenge_stops_before_account_lookup(self):
        self.challenge_mock.side_effect = app.ApiError(401, "Complete the security check and try again.")
        status, data = self.request("/api/auth/username-login", "POST", {"username": "Trent_One", "password": "pw"}, token=None)
        self.assertEqual(status, 401)
        self.assertNotIn("email", data)
        self.rate_limit_mock.assert_called_once_with("Trent_One", "127.0.0.1")
        self.challenge_mock.assert_called_once()
        self.feature_mock.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_username_login_proxies_verified_admin_resolution_and_redacts_email_field(self):
        status, data = self.request("/api/auth/username-login", "POST", {"username": "tReNt_One", "password": "correct horse"}, token=None)
        self.assertEqual(status, 200)
        self.assertNotIn(PRIVATE_EMAIL, json.dumps(data))
        self.assertNotIn("email", data.get("user", {}))
        self.assertEqual(data["user"]["id"], USER_ID)
        self.assertEqual(len(self.calls), 3)
        self.assertIn("username_key=eq.trent_one", self.calls[0][1])
        self.assertEqual(self.calls[0][2]["Authorization"], "Bearer " + service_jwt())
        self.assertIn("/auth/v1/admin/users/" + USER_ID, self.calls[1][1])
        self.assertEqual(self.calls[2][3], {"email": PRIVATE_EMAIL, "password": "correct horse"})
        self.assertEqual(self.calls[2][2]["apikey"], "mock-publishable-key")

    def test_username_login_fails_closed_without_service_secret(self):
        with patch.dict(os.environ, {"SUPABASE_SERVICE_ROLE_KEY": "", "SUPABASE_SECRET_KEY": ""}):
            with patch("app.username_feature_config", side_effect=app.ApiError(503, "Username sign-in is not configured yet.")):
                status, data = self.request("/api/auth/username-login", "POST", {"username": "trent_1", "password": "pw"}, token=None)
        self.assertEqual(status, 503)
        self.assertNotIn(PRIVATE_EMAIL, json.dumps(data))
        self.assertEqual(self.calls, [])

    def test_admin_lookup_failure_fails_closed_and_never_attempts_password_grant(self):
        self.mock.side_effect = [(200, [{"user_id": USER_ID}]), (503, {})]
        status, _ = self.request("/api/auth/username-login", "POST", {"username": "trent_1", "password": "pw"}, token=None)
        self.assertEqual(status, 503)
        self.assertEqual(self.mock.call_count, 2)
        last_url = self.mock.call_args_list[-1].args[1]
        self.assertNotIn("/auth/v1/token?grant_type=password", last_url)

    def test_username_login_uses_shared_limiter_and_same_generic_failure_path_for_unknown_names(self):
        status, data = self.request("/api/auth/username-login", "POST", {"username": "tReNt_One", "password": "wrong"}, token=None, extra_headers={"X-Forwarded-For": "203.0.113.70"})
        self.assertEqual(status, 401)
        self.assertEqual(data["error"], "That username and password were not accepted.")
        known_calls = list(self.calls)
        self.assertEqual(len(known_calls), 3)
        self.assertEqual(known_calls[-1][3], {"email": PRIVATE_EMAIL, "password": "wrong"})
        self.rate_limit_mock.assert_called_once_with("tReNt_One", "127.0.0.1")

        self.calls.clear()
        started = time.monotonic()
        status, data = self.request("/api/auth/username-login", "POST", {"username": "NoName", "password": "wrong"}, token=None)
        elapsed = time.monotonic() - started
        self.assertEqual(status, 401)
        self.assertEqual(data["error"], "That username and password were not accepted.")
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(self.calls[1][1].endswith("/" + app.UNKNOWN_USERNAME_USER_ID))
        dummy = self.calls[-1][3]
        self.assertTrue(dummy["email"].startswith("unknown-") and dummy["email"].endswith("@invalid.invalid"))
        self.assertNotEqual(dummy["password"], "wrong")
        self.assertGreaterEqual(elapsed, app.USERNAME_FAILURE_MIN_SECONDS)

    def test_unverified_username_uses_fresh_dummy_credentials(self):
        self.user = {"id": USER_ID, "email": PRIVATE_EMAIL, "email_confirmed_at": None, "confirmed_at": None}
        status, data = self.request("/api/auth/username-login", "POST", {"username": "Trent_One", "password": "pw"}, token=None)
        self.assertEqual(status, 401)
        self.assertEqual(data["error"], "That username and password were not accepted.")
        grant = self.calls[-1][3]
        self.assertTrue(grant["email"].startswith("unknown-") and grant["email"].endswith("@invalid.invalid"))
        self.assertNotEqual(grant["email"], PRIVATE_EMAIL)
        self.assertNotEqual(grant["password"], "pw")

    def test_unknown_and_unverified_dummy_grant_successes_are_always_discarded(self):
        original_upstream = self.mock.side_effect

        def synthetic_identity_collision(method, url, headers, payload=None):
            if "/auth/v1/token?grant_type=password" in url:
                self.calls.append((method, url, dict(headers), payload))
                return 200, {"access_token": "synthetic-access", "refresh_token": "synthetic-refresh", "user": {"id": "attacker"}}
            return original_upstream(method, url, headers, payload)

        self.mock.side_effect = synthetic_identity_collision
        cases = [
            ("NoName", "unknown-pass"),
            ("Trent_One", "unverified-pass"),
        ]
        dummy_grants = []
        for username, password in cases:
            self.calls.clear()
            if username == "Trent_One":
                self.user = {"id": USER_ID, "email": PRIVATE_EMAIL, "email_confirmed_at": None, "confirmed_at": None}
            status, data = self.request("/api/auth/username-login", "POST", {"username": username, "password": password}, token=None)
            self.assertEqual(status, 401)
            self.assertEqual(data, {"error": "That username and password were not accepted."})
            self.assertNotIn("access_token", data)
            self.assertEqual(len(self.calls), 3)
            grant = self.calls[-1][3]
            self.assertTrue(grant["email"].startswith("unknown-") and grant["email"].endswith("@invalid.invalid"))
            self.assertNotEqual(grant["password"], password)
            dummy_grants.append(grant)
        self.assertNotEqual(dummy_grants[0]["email"], dummy_grants[1]["email"])
        self.assertNotEqual(dummy_grants[0]["password"], dummy_grants[1]["password"])

    def test_username_login_fails_closed_when_distributed_limiter_is_unconfigured(self):
        with patch.dict(os.environ, {"UPSTASH_REDIS_REST_URL": "", "UPSTASH_REDIS_REST_TOKEN": ""}):
            with patch("app.distributed_login_rate_limited", new=self.distributed_limiter):
                status, _ = self.request("/api/auth/username-login", "POST", {"username": "trent_1", "password": "pw"}, token=None)
        self.assertEqual(status, 503)
        self.assertEqual(self.calls, [])

    def test_trusted_ip_fails_closed_without_explicit_mode_and_ignores_forwarded_headers(self):
        handler = SimpleNamespace(client_address=("198.51.100.4", 1234), headers={"X-Forwarded-For": "192.0.2.99"})
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(app.ApiError) as error:
                app.trusted_login_client_ip(handler)
        self.assertEqual(error.exception.status, 503)
        with patch.dict(os.environ, {"LOGIN_CLIENT_IP_MODE": "socket"}, clear=True):
            self.assertEqual(app.trusted_login_client_ip(handler), "198.51.100.4")

    def test_render_ingress_header_requires_trusted_peer_and_one_literal_client_ip(self):
        from http.client import parse_headers
        from io import BytesIO
        def headers(raw): return parse_headers(BytesIO(raw))
        env = {"LOGIN_CLIENT_IP_MODE": "render_cf_connecting_ip", "LOGIN_TRUSTED_PROXY_CIDRS": "10.0.0.0/8"}
        with patch.dict(os.environ, env, clear=True):
            valid = SimpleNamespace(client_address=("10.0.0.2", 1234), headers=headers(b"CF-Connecting-IP: 203.0.113.8\r\n\r\n"))
            self.assertEqual(app.trusted_login_client_ip(valid), "203.0.113.8")
            untrusted = SimpleNamespace(client_address=("198.51.100.4", 1234), headers=valid.headers)
            with self.assertRaises(app.ApiError):
                app.trusted_login_client_ip(untrusted)
            for raw in (b"\r\n", b"CF-Connecting-IP: 203.0.113.8, 192.0.2.4\r\n\r\n",
                        b"CF-Connecting-IP: 192.0.2.4\r\nCF-Connecting-IP: 203.0.113.8\r\n\r\n",
                        b"CF-Connecting-IP: not-an-ip\r\n\r\n"):
                handler = SimpleNamespace(client_address=("10.0.0.2", 1234), headers=headers(raw))
                with self.subTest(raw=raw), self.assertRaises(app.ApiError):
                    app.trusted_login_client_ip(handler)

    def test_render_ingress_header_without_verified_proxy_cidrs_fails_closed(self):
        from http.client import parse_headers
        from io import BytesIO
        handler = SimpleNamespace(client_address=("10.0.0.2", 1234),
                                  headers=parse_headers(BytesIO(b"CF-Connecting-IP: 203.0.113.8\r\n\r\n")))
        with patch.dict(os.environ, {"LOGIN_CLIENT_IP_MODE": "render_cf_connecting_ip"}, clear=True):
            with self.assertRaises(app.ApiError) as error:
                app.trusted_login_client_ip(handler)
        self.assertEqual(error.exception.status, 503)

    def test_proxy_ip_header_requires_trusted_peer_and_one_literal_address(self):
        from http.client import parse_headers
        from io import BytesIO
        def headers(raw):
            return parse_headers(BytesIO(raw))
        trusted = SimpleNamespace(client_address=("10.2.3.4", 1234), headers=headers(
            b"X-Real-IP: 203.0.113.8\r\nX-Forwarded-For: 192.0.2.99\r\n\r\n"))
        env = {"LOGIN_CLIENT_IP_MODE": "proxy_header", "LOGIN_TRUSTED_CLIENT_IP_HEADER": "X-Real-IP",
               "LOGIN_TRUSTED_PROXY_CIDRS": "10.0.0.0/8"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(app.trusted_login_client_ip(trusted), "203.0.113.8")
            untrusted = SimpleNamespace(client_address=("198.51.100.4", 1234), headers=trusted.headers)
            with self.assertRaises(app.ApiError):
                app.trusted_login_client_ip(untrusted)
            for raw in (b"X-Real-IP: 203.0.113.8, 192.0.2.4\r\n\r\n",
                        b"X-Real-IP: 192.0.2.4\r\nX-Real-IP: 203.0.113.8\r\n\r\n",
                        b"\r\n"):
                ambiguous = SimpleNamespace(client_address=trusted.client_address, headers=headers(raw))
                with self.subTest(raw=raw), self.assertRaises(app.ApiError):
                    app.trusted_login_client_ip(ambiguous)

    def test_proxy_trust_rejects_wildcard_cidr(self):
        env = {"LOGIN_CLIENT_IP_MODE": "render_cf_connecting_ip", "LOGIN_TRUSTED_PROXY_CIDRS": "0.0.0.0/0"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(app.ApiError) as error:
                app.login_ip_trust_config()
        self.assertEqual(error.exception.status, 503)

    def test_proxy_trust_rejects_split_wildcards(self):
        for cidrs in ("0.0.0.0/1,128.0.0.0/1", "::/1,8000::/1"):
            env = {"LOGIN_CLIENT_IP_MODE": "render_cf_connecting_ip", "LOGIN_TRUSTED_PROXY_CIDRS": cidrs}
            with self.subTest(cidrs=cidrs), patch.dict(os.environ, env, clear=True):
                with self.assertRaises(app.ApiError):
                    app.login_ip_trust_config()

    def test_mapped_addresses_use_canonical_peer_and_client_identity(self):
        from http.client import parse_headers
        from io import BytesIO
        env = {"LOGIN_CLIENT_IP_MODE": "proxy_header", "LOGIN_TRUSTED_CLIENT_IP_HEADER": "X-Real-IP",
               "LOGIN_TRUSTED_PROXY_CIDRS": "10.0.0.0/8"}
        handler = SimpleNamespace(client_address=("::ffff:10.0.0.2", 1234),
                                  headers=parse_headers(BytesIO(b"X-Real-IP: ::ffff:203.0.113.8\r\n\r\n")))
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(app.trusted_login_client_ip(handler), "203.0.113.8")
        env = {"UPSTASH_REDIS_REST_URL": "https://redis.example.test", "UPSTASH_REDIS_REST_TOKEN": "redis-test-token"}
        with patch.dict(os.environ, env, clear=True), patch("app.upstream", return_value=(200, {"result": [1, 1]})) as call:
            self.distributed_limiter("user", "203.0.113.8")
            direct_payload = call.call_args.args[3]
            self.distributed_limiter("user", "::ffff:203.0.113.8")
            self.assertEqual(direct_payload, call.call_args.args[3])

    def test_distributed_limiter_uses_atomic_pair_and_source_buckets_without_global_key(self):
        env = {"UPSTASH_REDIS_REST_URL": "https://redis.example.test", "UPSTASH_REDIS_REST_TOKEN": "redis-test-token"}
        with patch.dict(os.environ, env):
            with patch("app.upstream", return_value=(200, {"result": [1, 1]})) as redis_call:
                self.assertFalse(self.distributed_limiter("Trent_One", "203.0.113.8"))
            payload = redis_call.call_args.args[3]
            self.assertEqual(payload[0], "EVAL")
            self.assertIn("INCR", payload[1])
            self.assertIn("TTL", payload[1])
            self.assertIn("EXPIRE", payload[1])
            self.assertNotIn("GET", payload[1])
            self.assertEqual(payload[2], "2")
            self.assertEqual(len(payload), 6)
            self.assertEqual(payload[5], str(app.LOGIN_WINDOW_SECONDS))
            self.assertTrue(payload[3].startswith("steady:username-login:pair:"))
            self.assertTrue(payload[4].startswith("steady:username-login:source:"))
            self.assertNotIn("Trent_One", json.dumps(payload))
            self.assertNotIn("203.0.113.8", json.dumps(payload))
            with patch("app.upstream", return_value=(200, {"result": [app.LOGIN_USERNAME_MAX_ATTEMPTS + 1, 2]})):
                self.assertTrue(self.distributed_limiter("Trent_One", "203.0.113.8"))
            with patch("app.upstream", return_value=(200, {"result": [2, app.LOGIN_SOURCE_MAX_ATTEMPTS + 1]})):
                self.assertTrue(self.distributed_limiter("Other_Name", "203.0.113.8"))
            with patch("app.upstream", return_value=(503, {})):
                with self.assertRaises(app.ApiError) as error:
                    self.distributed_limiter("Trent_One", "203.0.113.8")
        self.assertEqual(error.exception.status, 503)

    def test_limit_keys_isolate_users_by_ip_and_share_source_budget_for_shared_ip(self):
        env = {"UPSTASH_REDIS_REST_URL": "https://redis.example.test", "UPSTASH_REDIS_REST_TOKEN": "redis-test-token"}
        payloads = []

        def simulate_redis(_method, _url, _headers, payload):
            payloads.append(payload)
            return 200, {"result": [1, 1]}

        with patch.dict(os.environ, env), patch("app.upstream", side_effect=simulate_redis):
            self.distributed_limiter("Trent_One", "203.0.113.8")
            self.distributed_limiter("Trent_One", "203.0.113.9")
            self.distributed_limiter("Other_Name", "203.0.113.8")
        # Changing source isolates the same username. Names sharing one source
        # share its aggregate budget but not their username/source sub-bucket.
        self.assertNotEqual(payloads[0][3], payloads[1][3])
        self.assertNotEqual(payloads[0][4], payloads[1][4])
        self.assertEqual(payloads[0][4], payloads[2][4])
        self.assertNotEqual(payloads[0][3], payloads[2][3])
        self.assertTrue(all("steady:username-login:global" not in json.dumps(p) for p in payloads))

    def test_source_limiter_blocks_before_username_lookups(self):
        self.rate_limit_mock.return_value = True
        status, data = self.request(
            "/api/auth/username-login", "POST", {"username": "guess_001", "password": "pw"},
            token=None, extra_headers={"X-Forwarded-For": "198.51.100.42"})
        self.assertEqual(status, 429)
        self.assertEqual(data["error"], "Too many sign-in attempts. Wait before trying again.")
        self.rate_limit_mock.assert_called_once_with("guess_001", "127.0.0.1")
        self.feature_mock.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_distributed_limiter_fails_closed_on_malformed_counter_results(self):
        env = {"UPSTASH_REDIS_REST_URL": "https://redis.example.test", "UPSTASH_REDIS_REST_TOKEN": "redis-test-token"}
        with patch.dict(os.environ, env):
            for response in ((200, {"result": 1}), (200, {"result": [1]}),
                             (200, {"result": [1, True]}), (503, {})):
                with self.subTest(response=response), patch("app.upstream", return_value=response):
                    with self.assertRaises(app.ApiError) as error:
                        self.distributed_limiter("Trent_One", "203.0.113.8")
                    self.assertEqual(error.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
