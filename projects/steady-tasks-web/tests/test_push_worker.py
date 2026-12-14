import json
import os
import time
import unittest
from unittest.mock import Mock, call, patch

from reminder_dispatcher import worker


class _Response:
    status_code = 201


def _valid_payload_sender(**kwargs):
    """Offline, importable sender used by the subprocess tests."""
    assert kwargs['subscription_info']['endpoint'] == 'https://fcm.googleapis.com/fcm/send/token'
    assert kwargs['ttl'] == 300
    assert kwargs['timeout'] == (5, worker.PROVIDER_TIMEOUT_SECONDS - 5)
    payload = json.loads(kwargs['data'])
    assert payload == {
        'title': 'Steady Tasks reminder',
        'body': 'A task deadline has arrived. Open Steady Tasks to review it.',
    }
    return _Response()


def _hanging_sender(**kwargs):
    # Models an uncooperative/trickling provider without making a network call.
    time.sleep(30)
    return _Response()


def _crashing_sender(**kwargs):
    # Simulate abrupt child death, bypassing Python exception handling.
    os._exit(23)


class PushWorkerTests(unittest.TestCase):
    def setUp(self):
        self.settings = worker.Settings(
            'https://example.supabase.co', 'server-only-test-token',
            'A' * 60, 'https://example.invalid/contact')
        self.subscription = {
            'endpoint': 'https://fcm.googleapis.com/fcm/send/token',
            'keys': {'p256dh': 'A' * 50, 'auth': 'B' * 20},
        }

    def test_endpoint_allowlist_and_ssrf_rejections(self):
        self.assertTrue(worker.valid_endpoint('https://fcm.googleapis.com/fcm/send/token?secret=abc'))
        self.assertTrue(worker.valid_endpoint('https://updates.push.services.mozilla.com/wpush/v2/abc'))
        for endpoint in (
            'http://fcm.googleapis.com/x',
            'https://fcm.googleapis.com.evil.invalid/x',
            'https://evilfcm.googleapis.com/x',
            'https://127.0.0.1/x',
            'https://fcm.googleapis.com:443/x',
            'https://user@fcm.googleapis.com/x',
            'https://fcm.googleapis.com/x#fragment',
            'https://169.254.169.254/latest/meta-data',
            'https://example.invalid/x',
        ):
            with self.subTest(endpoint=endpoint):
                self.assertFalse(worker.valid_endpoint(endpoint))

    def test_send_rejects_invalid_destination_before_provider(self):
        provider = Mock()
        with self.assertRaises(worker.DeliveryError) as caught:
            worker.send_web_push(self.settings, {
                'endpoint': 'https://localhost/private',
                'keys': {'p256dh': 'A' * 50, 'auth': 'B' * 20},
            }, sender=(Exception, provider))
        self.assertTrue(caught.exception.permanent)
        self.assertTrue(caught.exception.revoke_destination)
        provider.assert_not_called()

    def test_push_sender_payload_has_no_task_details(self):
        captured = {}
        def send(**kwargs):
            captured.update(kwargs)
            return _Response()
        worker.send_web_push(self.settings, self.subscription, sender=(Exception, send))
        self.assertEqual(captured['ttl'], 300)
        self.assertEqual(captured['timeout'], (5, worker.PROVIDER_TIMEOUT_SECONDS - 5))
        self.assertLess(worker.MAX_JOB_IO_SECONDS, worker.LEASE_SECONDS)
        self.assertLess(worker.PUSH_HARD_DEADLINE_SECONDS + 2 * worker.PROCESS_STOP_GRACE_SECONDS,
                        worker.LEASE_SECONDS)
        import requests
        self.assertIsInstance(captured['requests_session'], requests.Session)
        self.assertNotIn('task title', captured['data'].lower())
        self.assertNotIn('private task', captured['data'].lower())

    def test_bounded_push_success_sends_generic_payload(self):
        worker.send_web_push_bounded(self.settings, self.subscription,
                                     sender=(Exception, _valid_payload_sender), deadline_seconds=5)

    def test_bounded_push_deadline_terminates_hanging_sender(self):
        started = time.monotonic()
        with self.assertRaises(worker.DeliveryError) as caught:
            worker.send_web_push_bounded(self.settings, self.subscription,
                                         sender=(Exception, _hanging_sender), deadline_seconds=0.25)
        elapsed = time.monotonic() - started
        self.assertEqual(caught.exception.error_class, 'push_deadline_exceeded')
        self.assertLess(elapsed, 8)
        self.assertFalse(any(child.name == 'steady-push-send' for child in __import__('multiprocessing').active_children()))

    def test_bounded_push_classifies_abrupt_process_failure_safely(self):
        with self.assertRaises(worker.DeliveryError) as caught:
            worker.send_web_push_bounded(self.settings, self.subscription,
                                         sender=(Exception, _crashing_sender), deadline_seconds=5)
        self.assertEqual(caught.exception.error_class, 'push_worker_process_error')

    def test_guarded_transport_blocks_redirects_and_rechecks_target(self):
        session = worker._guarded_requests_session()
        try:
            self.assertFalse(session.trust_env)
            with patch('requests.Session.request', return_value=Mock()) as base_request:
                session.request('POST', 'https://fcm.googleapis.com/fcm/send/token')
                base_request.assert_called_once()
                self.assertIs(base_request.call_args.kwargs['allow_redirects'], False)
                with self.assertRaises(ValueError):
                    session.request('POST', 'https://attacker.invalid/steal')
                base_request.assert_called_once()
        finally:
            session.close()

    def test_claims_jobs_serially_to_preserve_each_lease(self):
        store = Mock()
        store.claim.side_effect = [
            [{'id': 'job-1', 'lease_token': 'lease-1'}],
            [{'id': 'job-2', 'lease_token': 'lease-2'}],
            [],
        ]
        store.prepare.side_effect = [None, None]
        result = worker.run_once(self.settings, store, batch_size=3)
        self.assertEqual(result, {'claimed': 2, 'sent': 0, 'suppressed': 2, 'failed': 0})
        self.assertEqual(store.claim.call_args_list, [call(1), call(1), call(1)])

    def test_run_once_push_only_and_completion(self):
        store = Mock()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        result = worker.run_once(self.settings, store, sender=(Exception, _valid_payload_sender))
        self.assertEqual(result, {'claimed': 1, 'sent': 1, 'suppressed': 0, 'failed': 0})
        store.enqueue.assert_called_once_with()
        store.finish.assert_called_once_with('job-1', 'lease-1')
        store.fail.assert_not_called()

    def test_run_once_bounds_hanging_sender_and_fails_current_lease(self):
        store = Mock()
        store.claim.side_effect = [
            [{'id': 'job-1', 'lease_token': 'lease-1'}],
            [{'id': 'job-2', 'lease_token': 'lease-2'}],
            [],
        ]
        store.prepare.side_effect = [{'subscription': self.subscription}, None]
        bounded_sender = worker.send_web_push_bounded

        def short_deadline_sender(settings, subscription, sender=None):
            return bounded_sender(settings, subscription, sender=sender, deadline_seconds=0.25)

        started = time.monotonic()
        with patch.object(worker, 'send_web_push_bounded', side_effect=short_deadline_sender) as bounded:
            result = worker.run_once(self.settings, store, batch_size=2,
                                     sender=(Exception, _hanging_sender))
        elapsed = time.monotonic() - started

        self.assertEqual(result, {'claimed': 2, 'sent': 0, 'suppressed': 1, 'failed': 1})
        self.assertLess(elapsed, 8)
        bounded.assert_called_once_with(self.settings, self.subscription,
                                        sender=(Exception, _hanging_sender))
        self.assertEqual(store.claim.call_args_list, [call(1), call(1)])
        store.fail.assert_called_once_with('job-1', 'lease-1', 'push_deadline_exceeded', False, False)
        store.finish.assert_not_called()
        self.assertFalse(any(child.name == 'steady-push-send'
                             for child in __import__('multiprocessing').active_children()))

    def test_old_or_cancelled_job_is_suppressed(self):
        store = Mock()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = None
        result = worker.run_once(self.settings, store)
        self.assertEqual(result['suppressed'], 1)
        store.finish.assert_not_called()

    def test_settings_reject_missing_or_public_service_key(self):
        with self.assertRaises(worker.ConfigurationError):
            worker.Settings.from_env({})
        with self.assertRaises(worker.ConfigurationError):
            worker.Settings.from_env({
                'SUPABASE_URL': 'https://example.supabase.co',
                'SUPABASE_SERVICE_ROLE_KEY': 'sb_publishable_not-secret',
                'VAPID_PRIVATE_KEY': 'A' * 60,
                'VAPID_SUBJECT': 'https://example.invalid/contact',
            })

    def test_no_email_delivery_implementation(self):
        self.assertFalse(hasattr(worker, 'send_email'))
        self.assertNotIn('email_sender', worker.run_once.__code__.co_varnames)


if __name__ == '__main__':
    unittest.main()
