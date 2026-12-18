import json
import os
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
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

    def _new_store(self):
        store = Mock()
        store.begin.return_value = True
        store.finish.return_value = True
        store.fail.return_value = True
        return store

    def test_endpoint_allowlist_and_ssrf_rejections(self):
        self.assertTrue(worker.valid_endpoint('https://fcm.googleapis.com/fcm/send/token?secret=abc'))
        self.assertTrue(worker.valid_endpoint('https://updates.push.services.mozilla.com/wpush/v2/abc'))
        for endpoint in (
            'http://fcm.googleapis.com/x',
            'https://fcm.googleapis.com.evil.invalid/x',
            'https://evilfcm.googleapis.com/x',
            'https://127.0.0.1/x',
            'https://fcm.googleapis.com:443/x',
            'https://fcm.googleapis.com:/x',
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

    def _with_delayed_parent_clock(self, operation):
        # Simulate the parent being descheduled *after* the child has exited,
        # without a slow, flaky sleep. The actual child clock is unaffected.
        import multiprocessing.process
        original_join = multiprocessing.process.BaseProcess.join
        real_clock = time.monotonic
        delayed = [False]
        def join_then_delay(process, timeout=None):
            original_join(process, timeout)
            if not process.is_alive():
                delayed[0] = True
        def parent_clock():
            return real_clock() + (100.0 if delayed[0] else 0.0)
        with patch.object(multiprocessing.process.BaseProcess, 'join', join_then_delay), \
             patch.object(worker.time, 'monotonic', parent_clock):
            return operation()

    def test_completed_success_does_not_retry_when_parent_resumes_late(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        result = self._with_delayed_parent_clock(
            lambda: worker.run_once(self.settings, store, sender=(Exception, _valid_payload_sender)))
        self.assertEqual(result, {'claimed': 1, 'sent': 1, 'suppressed': 0, 'failed': 0})
        store.finish.assert_called_once_with('job-1', 'lease-1')
        store.fail.assert_not_called()

    def test_crashed_child_not_misreported_as_timeout_when_parent_resumes_late(self):
        def send():
            with self.assertRaises(worker.DeliveryError) as caught:
                worker.send_web_push_bounded(self.settings, self.subscription,
                    sender=(Exception, _crashing_sender), deadline_seconds=5)
            return caught.exception.error_class
        self.assertEqual(self._with_delayed_parent_clock(send), 'push_worker_process_error')

    def _fake_completed_child(self, envelope, alive=False):
        context = Mock()
        receive, send = Mock(), Mock()
        receive.poll.return_value = True
        receive.recv.return_value = envelope
        context.Pipe.return_value = (receive, send)
        process = context.Process.return_value
        process.is_alive.return_value = alive
        return context, process, receive

    def test_malformed_or_absent_result_cannot_be_accepted(self):
        malformed = [
            None, (), 'ok', ('ok', 'extra'),
            ('completed', 100.5, None),
            ('completed', float('nan'), ('ok',)),
            ('completed', 100.5, ('delivery', 'bad error', False, False)),
        ]
        for envelope in malformed:
            with self.subTest(envelope=envelope):
                context, _, _ = self._fake_completed_child(envelope)
                with patch.object(worker.multiprocessing, 'get_context', return_value=context), \
                     patch.object(worker.time, 'monotonic', side_effect=[100.0, 100.1]):
                    with self.assertRaises(worker.DeliveryError) as caught:
                        worker.send_web_push_bounded(self.settings, self.subscription, deadline_seconds=1)
                self.assertIn(caught.exception.error_class, ('push_worker_process_error', 'push_worker_error'))

    def test_provider_result_completed_after_deadline_is_rejected(self):
        context, _, _ = self._fake_completed_child(('completed', 101.01, ('ok',)))
        with (
            patch.object(worker.multiprocessing, 'get_context', return_value=context),
            patch.object(worker.time, 'monotonic', side_effect=[100.0, 100.1]),
        ):
            with self.assertRaises(worker.DeliveryError) as caught:
                worker.send_web_push_bounded(self.settings, self.subscription, deadline_seconds=1)
        self.assertEqual(caught.exception.error_class, 'push_deadline_exceeded')

    def test_ack_is_preserved_after_stopping_lingering_child(self):
        context, process, _ = self._fake_completed_child(('completed', 100.5, ('ok',)), alive=True)
        with patch.object(worker.multiprocessing, 'get_context', return_value=context), \
             patch.object(worker.time, 'monotonic', side_effect=[100.0, 100.1]), \
             patch.object(worker, '_stop_push_process', return_value=False) as stop:
            worker.send_web_push_bounded(self.settings, self.subscription, deadline_seconds=1)
        stop.assert_called_once_with(process)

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
        store = self._new_store()
        store.claim.side_effect = [
            [{'id': 'job-1', 'lease_token': 'lease-1'}],
            [{'id': 'job-2', 'lease_token': 'lease-2'}],
            [],
        ]
        store.prepare.side_effect = [None, None]
        result = worker.run_once(self.settings, store, batch_size=3)
        self.assertEqual(result, {'claimed': 2, 'sent': 0, 'suppressed': 2, 'failed': 0})
        self.assertEqual(store.claim.call_args_list, [call(1), call(1), call(1)])

    def test_cleanup_failure_stops_tick_before_enqueue_or_sends(self):
        store = self._new_store()
        store.cleanup.side_effect = worker.RpcError('cleanup unavailable')
        with self.assertRaises(worker.RpcError):
            worker.run_once(self.settings, store, sender=(Exception, _valid_payload_sender))
        store.cleanup.assert_called_once_with(500)
        store.enqueue.assert_not_called()
        store.claim.assert_not_called()
        store.begin.assert_not_called()

    def test_run_once_push_only_and_completion(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        result = worker.run_once(self.settings, store, sender=(Exception, _valid_payload_sender))
        self.assertEqual(result, {'claimed': 1, 'sent': 1, 'suppressed': 0, 'failed': 0})
        store.enqueue.assert_called_once_with()
        store.finish.assert_called_once_with('job-1', 'lease-1')
        store.fail.assert_not_called()

    def test_run_once_bounds_hanging_sender_and_fails_current_lease(self):
        store = self._new_store()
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
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = None
        result = worker.run_once(self.settings, store)
        self.assertEqual(result['suppressed'], 1)
        store.finish.assert_not_called()

    def test_rpc_redirect_is_rejected_before_service_role_headers_are_forwarded(self):
        forwarded_headers = []

        class CaptureHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                forwarded_headers.append((self.headers.get('Authorization'), self.headers.get('apikey')))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        target = HTTPServer(('127.0.0.1', 0), CaptureHandler)

        class RedirectHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(302)
                self.send_header('Location', f'http://127.0.0.1:{target.server_port}/capture')
                self.end_headers()

            def log_message(self, *args):
                pass

        redirector = HTTPServer(('127.0.0.1', 0), RedirectHandler)
        threads = [Thread(target=server.serve_forever, daemon=True)
                   for server in (target, redirector)]
        for thread in threads:
            thread.start()
        try:
            settings = worker.Settings(
                f'http://127.0.0.1:{redirector.server_port}',
                'server-only-test-token', 'A' * 60, 'https://example.invalid/contact')
            rpc = worker.SupabaseRPC(settings)
            with self.assertRaises(worker.RpcError) as caught:
                rpc.call('claim_reminder_jobs', {'p_limit': 1})
            self.assertIn('HTTP 302', str(caught.exception))
            self.assertEqual(forwarded_headers, [])
        finally:
            redirector.shutdown()
            target.shutdown()
            redirector.server_close()
            target.server_close()
            for thread in threads:
                thread.join(timeout=2)

    def test_begin_rpc_uses_allowlisted_delivery_rpc(self):
        rpc = worker.SupabaseRPC(self.settings)
        with patch.object(rpc, 'call', return_value=True) as call_rpc:
            self.assertIs(rpc.begin('job-1', 'lease-1'), True)
        call_rpc.assert_called_once_with('begin_reminder_delivery', {
            'p_job_id': 'job-1', 'p_lease_token': 'lease-1',
        })
        self.assertIn('begin_reminder_delivery', worker.SupabaseRPC.ALLOWED)

    def test_begin_must_confirm_literal_true_before_provider(self):
        for begin_result in (False, None, 1, 'true'):
            with self.subTest(begin_result=begin_result):
                store = self._new_store()
                store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
                store.prepare.return_value = {'subscription': self.subscription}
                store.begin.return_value = begin_result
                with patch.object(worker, 'send_web_push_bounded') as send:
                    result = worker.run_once(self.settings, store)
                self.assertEqual(result, {'claimed': 1, 'sent': 0, 'suppressed': 0, 'failed': 1})
                send.assert_not_called()
                store.finish.assert_not_called()
                store.fail.assert_not_called()

    def test_begin_transport_error_does_not_send_and_attempts_conservative_fail(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        store.begin.side_effect = worker.RpcError('response lost')
        with patch.object(worker, 'send_web_push_bounded') as send:
            result = worker.run_once(self.settings, store)
        self.assertEqual(result, {'claimed': 1, 'sent': 0, 'suppressed': 0, 'failed': 1})
        send.assert_not_called()
        store.fail.assert_called_once_with('job-1', 'lease-1', 'begin_ack_unknown', False, False)
        store.finish.assert_not_called()

    def test_provider_acceptance_with_lost_finish_is_not_reported_success(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        store.finish.side_effect = worker.RpcError('finish response lost')
        result = worker.run_once(self.settings, store,
                                 sender=(Exception, _valid_payload_sender))
        self.assertEqual(result, {'claimed': 1, 'sent': 0, 'suppressed': 0, 'failed': 1})
        store.begin.assert_called_once_with('job-1', 'lease-1')
        store.finish.assert_called_once_with('job-1', 'lease-1')
        store.fail.assert_called_once_with('job-1', 'lease-1', 'finish_ack_unknown', False, False)

    def test_unconfirmed_finish_is_failed_even_when_rpc_returns_non_boolean(self):
        for finish_result in (False, None, 1, 'true'):
            with self.subTest(finish_result=finish_result):
                store = self._new_store()
                store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
                store.prepare.return_value = {'subscription': self.subscription}
                store.finish.return_value = finish_result
                with patch.object(worker, 'send_web_push_bounded') as send:
                    result = worker.run_once(self.settings, store)
                self.assertEqual(result, {'claimed': 1, 'sent': 0, 'suppressed': 0, 'failed': 1})
                send.assert_called_once()
                store.fail.assert_called_once_with('job-1', 'lease-1', 'finish_ack_unknown', False, False)

    def test_finish_failure_rpc_leaves_delivery_for_manual_review(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        store.finish.side_effect = worker.RpcError('finish response lost')
        store.fail.side_effect = worker.RpcError('fail RPC unavailable')
        with patch.object(worker, 'send_web_push_bounded') as send:
            result = worker.run_once(self.settings, store)
        self.assertEqual(result, {'claimed': 1, 'sent': 0, 'suppressed': 0, 'failed': 1})
        send.assert_called_once()
        store.fail.assert_called_once_with('job-1', 'lease-1', 'finish_ack_unknown', False, False)

    def test_crash_after_begin_leaves_no_worker_retry_or_false_success(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        with patch.object(worker, 'send_web_push_bounded', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                worker.run_once(self.settings, store)
        store.begin.assert_called_once_with('job-1', 'lease-1')
        store.finish.assert_not_called()
        store.fail.assert_not_called()

    def test_run_once_child_crash_is_failed_after_begin_not_retried(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        result = worker.run_once(self.settings, store,
                                 sender=(Exception, _crashing_sender))
        self.assertEqual(result, {'claimed': 1, 'sent': 0, 'suppressed': 0, 'failed': 1})
        store.begin.assert_called_once_with('job-1', 'lease-1')
        store.finish.assert_not_called()
        store.fail.assert_called_once_with('job-1', 'lease-1', 'push_worker_process_error', False, False)

    def test_unconfirmed_fail_ack_is_logged_without_claiming_success(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        store.finish.side_effect = worker.RpcError('finish response lost')
        store.fail.return_value = False
        with self.assertLogs(worker.LOG, level='ERROR') as captured:
            result = worker.run_once(self.settings, store,
                                     sender=(Exception, _valid_payload_sender))
        self.assertEqual(result['sent'], 0)
        self.assertEqual(result['failed'], 1)
        self.assertTrue(any('fail_ack_unconfirmed' in line for line in captured.output))

    def test_two_worker_begin_gate_allows_only_one_provider_attempt(self):
        store = self._new_store()
        store.claim.return_value = [{'id': 'job-1', 'lease_token': 'lease-1'}]
        store.prepare.return_value = {'subscription': self.subscription}
        store.begin.side_effect = [True, False]
        with patch.object(worker, 'send_web_push_bounded') as send:
            first = worker.run_once(self.settings, store)
            second = worker.run_once(self.settings, store)
        self.assertEqual(first['sent'], 1)
        self.assertEqual(second['sent'], 0)
        self.assertEqual(second['failed'], 1)
        self.assertEqual(store.begin.call_count, 2)
        self.assertEqual(send.call_count, 1)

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
