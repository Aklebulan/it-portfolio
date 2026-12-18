import base64
import json
import os
import unittest
from unittest.mock import patch

import app


def service_jwt():
    payload = base64.urlsafe_b64encode(json.dumps({"role": "service_role"}).encode()).decode().rstrip("=")
    return "eyJhbGciOiJIUzI1NiJ9." + payload + ".test-signature"


READY_ENV = {
    "SUPABASE_URL": "https://readiness-test.supabase.co",
    "SUPABASE_PUBLISHABLE_KEY": "mock-publishable-key",
    "SUPABASE_SERVICE_ROLE_KEY": service_jwt(),
    "SUPABASE_SECRET_KEY": "",
    "UPSTASH_REDIS_REST_URL": "https://redis.example.test",
    "UPSTASH_REDIS_REST_TOKEN": "redis-token",
    "LOGIN_CLIENT_IP_MODE": "socket",
    "TURNSTILE_SITE_KEY": "public-site-key",
    "TURNSTILE_SECRET_KEY": "private-test-secret",
    "USERNAME_CHALLENGE_HOSTNAME": "steady-task-staging.onrender.com",
}

OPENAPI_READY = {"openapi": "3.0.0", "paths": {
    "/account_usernames": {"get": {"parameters": []}},
    "/rpc/claim_account_username": {
        "post": {"requestBody": {"content": {"application/json": {
            "schema": {"type": "object", "properties": {"requested_username": {"type": "string"}}}
        }}}}
    },
}}


class UsernameReadinessTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, READY_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)

    def fake_probe(self, method, url, headers, payload=None):
        if url == READY_ENV["UPSTASH_REDIS_REST_URL"]:
            self.assertEqual(payload, ["PING"])
            return 200, {"result": "PONG"}
        if url.endswith("/account_usernames?select=user_id&limit=0"):
            return 200, []
        if url.endswith("/rest/v1/"):
            return 200, OPENAPI_READY
        raise AssertionError("Unexpected readiness request: %s %s" % (method, url))

    def test_missing_secret_or_limiter_disables_username_readiness(self):
        with patch.dict(os.environ, {"SUPABASE_SERVICE_ROLE_KEY": "", "SUPABASE_SECRET_KEY": ""}):
            with patch("app.upstream") as upstream:
                with self.assertRaises(app.ApiError) as error:
                    app.username_feature_config()
        self.assertEqual(error.exception.status, 503)
        upstream.assert_not_called()

        with patch.dict(os.environ, {"UPSTASH_REDIS_REST_URL": "", "UPSTASH_REDIS_REST_TOKEN": ""}):
            with patch("app.upstream") as upstream:
                with self.assertRaises(app.ApiError) as error:
                    app.username_feature_config()
        self.assertEqual(error.exception.status, 503)
        upstream.assert_not_called()

    def test_missing_challenge_configuration_disables_username_setup_before_network_calls(self):
        for key in ("TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY", "USERNAME_CHALLENGE_HOSTNAME"):
            with self.subTest(key=key), patch.dict(os.environ, {key: ""}):
                with patch("app.upstream") as upstream:
                    with self.assertRaises(app.ApiError) as error:
                        app.username_feature_config()
                    self.assertEqual(error.exception.status, 503)
                    upstream.assert_not_called()

    def test_missing_ip_trust_configuration_disables_username_setup_before_network_calls(self):
        cases = (
            {"LOGIN_CLIENT_IP_MODE": ""},
            {"LOGIN_CLIENT_IP_MODE": "render_cf_connecting_ip", "LOGIN_TRUSTED_PROXY_CIDRS": ""},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides), patch.dict(os.environ, overrides):
                with patch("app.upstream") as upstream:
                    with self.assertRaises(app.ApiError) as error:
                        app.username_feature_config()
                self.assertEqual(error.exception.status, 503)
                upstream.assert_not_called()

    def test_missing_migration_table_fails_closed_before_username_lookup(self):
        def missing_table(method, url, headers, payload=None):
            if url == READY_ENV["UPSTASH_REDIS_REST_URL"]:
                return 200, {"result": "PONG"}
            if url.endswith("/account_usernames?select=user_id&limit=0"):
                return 404, {"message": "not found"}
            raise AssertionError("Readiness continued after missing table: " + url)

        with patch("app.upstream", side_effect=missing_table) as upstream:
            with self.assertRaises(app.ApiError) as error:
                app.username_feature_config()
        self.assertEqual(error.exception.status, 503)
        self.assertEqual(upstream.call_count, 2)

    def test_migration_missing_claim_rpc_fails_closed(self):
        schema_without_rpc = {"paths": {"/account_usernames": {"get": {"parameters": []}}}}

        def missing_rpc(method, url, headers, payload=None):
            if url == READY_ENV["UPSTASH_REDIS_REST_URL"]:
                return 200, {"result": "PONG"}
            if url.endswith("/account_usernames?select=user_id&limit=0"):
                return 200, []
            if url.endswith("/rest/v1/"):
                return 200, schema_without_rpc
            raise AssertionError("Unexpected readiness request: " + url)

        with patch("app.upstream", side_effect=missing_rpc):
            with self.assertRaises(app.ApiError) as error:
                app.username_feature_config()
        self.assertEqual(error.exception.status, 503)

    def test_all_prerequisites_and_migration_endpoints_enable_feature(self):
        with patch("app.upstream", side_effect=self.fake_probe) as upstream:
            result = app.username_feature_config()
        self.assertEqual(result, (
            READY_ENV["SUPABASE_URL"], READY_ENV["SUPABASE_PUBLISHABLE_KEY"],
            READY_ENV["SUPABASE_SERVICE_ROLE_KEY"]))
        self.assertEqual(upstream.call_count, 3)

    def test_readiness_bit_is_false_on_unconfigured_feature_and_true_when_ready(self):
        user = {"id": "user-id", "email_confirmed_at": "2026-12-01T00:00:00Z"}
        with patch("app.bearer_user_record", return_value=(READY_ENV["SUPABASE_URL"], "public", user)):
            with patch("app.username_feature_config", side_effect=app.ApiError(503, "not ready")):
                self.assertEqual(app.username_feature_ready("user-token"), {"ready": False})
            with patch("app.username_feature_config", return_value=("base", "key", "secret")):
                self.assertEqual(app.username_feature_ready("user-token"), {"ready": True})

    def test_unverified_user_never_gets_username_setup_readiness(self):
        user = {"id": "user-id", "email_confirmed_at": None, "confirmed_at": None}
        with patch("app.bearer_user_record", return_value=(READY_ENV["SUPABASE_URL"], "public", user)):
            with patch("app.username_feature_config") as readiness_probe:
                self.assertEqual(app.username_feature_ready("user-token"), {"ready": False})
        readiness_probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
