import json
import os
import unittest
import urllib.error
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs

import app

ENV = {
    "TURNSTILE_SITE_KEY": "public-test-site-key",
    "TURNSTILE_SECRET_KEY": "private-test-secret",
    "USERNAME_CHALLENGE_HOSTNAME": "steady-task-staging.onrender.com",
}


class UsernameChallengeTests(unittest.TestCase):
    def verify_response(self, result):
        response = MagicMock()
        response.status = 200
        response.read.return_value = json.dumps(result).encode()
        context = MagicMock()
        context.__enter__.return_value = response
        return context

    def test_success_binds_token_action_hostname_and_trusted_ip(self):
        result = {"success": True, "hostname": ENV["USERNAME_CHALLENGE_HOSTNAME"], "action": "username_login"}
        with patch.dict(os.environ, ENV, clear=True), patch("app.urllib.request.urlopen", return_value=self.verify_response(result)) as open_request:
            self.assertTrue(app.verify_username_challenge("one-time-token", "203.0.113.5"))
        request = open_request.call_args.args[0]
        self.assertEqual(request.full_url, "https://challenges.cloudflare.com/turnstile/v0/siteverify")
        self.assertEqual(request.get_method(), "POST")
        body = parse_qs(request.data.decode())
        self.assertEqual(body["secret"], [ENV["TURNSTILE_SECRET_KEY"]])
        self.assertEqual(body["response"], ["one-time-token"])
        self.assertEqual(body["remoteip"], ["203.0.113.5"])

    def test_rejects_missing_token_failed_challenge_wrong_hostname_or_action(self):
        good = {"success": True, "hostname": ENV["USERNAME_CHALLENGE_HOSTNAME"], "action": "username_login"}
        bad_results = [
            {"success": False, "hostname": ENV["USERNAME_CHALLENGE_HOSTNAME"], "action": "username_login"},
            {"success": True, "hostname": "attacker.example", "action": "username_login"},
            {"success": True, "hostname": ENV["USERNAME_CHALLENGE_HOSTNAME"], "action": "other"},
        ]
        with patch.dict(os.environ, ENV, clear=True):
            with self.assertRaises(app.ApiError) as missing:
                app.verify_username_challenge("", "203.0.113.5")
            self.assertEqual(missing.exception.status, 401)
            for result in bad_results:
                with self.subTest(result=result), patch("app.urllib.request.urlopen", return_value=self.verify_response(result)):
                    with self.assertRaises(app.ApiError) as rejected:
                        app.verify_username_challenge("one-time-token", "203.0.113.5")
                    self.assertEqual(rejected.exception.status, 401)

    def test_missing_configuration_and_verification_outage_fail_closed(self):
        with patch.dict(os.environ, {}, clear=True), patch("app.urllib.request.urlopen") as open_request:
            with self.assertRaises(app.ApiError) as missing:
                app.verify_username_challenge("token", "203.0.113.5")
            self.assertEqual(missing.exception.status, 503)
            open_request.assert_not_called()
        with patch.dict(os.environ, ENV, clear=True), patch("app.urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(app.ApiError) as outage:
                app.verify_username_challenge("token", "203.0.113.5")
            self.assertEqual(outage.exception.status, 503)

    def test_rejects_oversized_response_and_non_200(self):
        with patch.dict(os.environ, ENV, clear=True):
            response = MagicMock(); response.status = 200; response.read.return_value = b"x" * 65537
            context = MagicMock(); context.__enter__.return_value = response
            with patch("app.urllib.request.urlopen", return_value=context), self.assertRaises(app.ApiError) as oversized:
                app.verify_username_challenge("token", "203.0.113.5")
            self.assertEqual(oversized.exception.status, 503)
            response.status = 503; response.read.return_value = b"{}"
            with patch("app.urllib.request.urlopen", return_value=context), self.assertRaises(app.ApiError) as bad_status:
                app.verify_username_challenge("token", "203.0.113.5")
            self.assertEqual(bad_status.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
