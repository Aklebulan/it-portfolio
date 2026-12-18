import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import app


class UpstreamRedirectTests(unittest.TestCase):
    def test_redirects_fail_closed_without_contacting_target(self):
        reached = []

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                reached.append(dict(self.headers))
                self.send_response(200)
                self.end_headers()
            do_POST = do_GET
            def log_message(self, *args):
                pass

        class Redirect(BaseHTTPRequestHandler):
            status = 302
            def do_GET(self):
                self.send_response(self.status)
                self.send_header('Location', target_url)
                self.end_headers()
            do_POST = do_GET
            def log_message(self, *args):
                pass

        target = ThreadingHTTPServer(('127.0.0.1', 0), Target)
        target_url = 'http://127.0.0.1:%s/' % target.server_port
        source = ThreadingHTTPServer(('127.0.0.1', 0), Redirect)
        threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (target, source)]
        for thread in threads:
            thread.start()
        try:
            source_url = 'http://127.0.0.1:%s/' % source.server_port
            for status in (301, 302, 303, 307, 308):
                for method in ('GET', 'POST'):
                    with self.subTest(status=status, method=method):
                        Redirect.status = status
                        with self.assertRaises(app.ApiError) as error:
                            app.upstream(method, source_url, {'Authorization': 'Bearer fake-secret', 'apikey': 'fake-key'}, {'password': 'fake-password'} if method == 'POST' else None)
                        self.assertEqual(error.exception.status, 503)
                        self.assertEqual(reached, [])
        finally:
            for server in (target, source):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=2)

    def test_success_and_non_redirect_http_error_remain_supported(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(400 if self.path == '/error' else 200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'ok': self.path != '/error'}).encode())
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = 'http://127.0.0.1:%s' % server.server_port
            self.assertEqual(app.upstream('GET', url + '/ok', {}), (200, {'ok': True}))
            self.assertEqual(app.upstream('GET', url + '/error', {}), (400, {'ok': False}))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
