import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler

import app


class ServerHardeningTests(unittest.TestCase):
    def test_request_thread_cap_rejects_excess_connections_with_503(self):
        entered = threading.Event()
        release = threading.Event()

        class PausingHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                entered.set()
                release.wait(2)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, fmt, *args):
                pass

        server = app.Server(("127.0.0.1", 0), PausingHandler,
                            max_concurrent_requests=1, read_timeout=1)
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        first = socket.create_connection(server.server_address, timeout=1)
        second = None
        try:
            first.sendall(b"GET /hold HTTP/1.0\r\nHost: localhost\r\n\r\n")
            self.assertTrue(entered.wait(1), "first request did not enter handler")
            second = socket.create_connection(server.server_address, timeout=1)
            second.sendall(b"GET /fast HTTP/1.0\r\nHost: localhost\r\n\r\n")
            response = second.recv(1024)
            self.assertIn(b"HTTP/1.1 503 Service Unavailable", response)
            self.assertEqual(server._request_slots._value, 0)
        finally:
            release.set()
            first.close()
            if second is not None:
                second.close()
            server.shutdown()
            server.server_close()
            serving.join(timeout=2)
        self.assertFalse(serving.is_alive())

    def test_idle_incomplete_headers_are_closed_by_read_timeout(self):
        server = app.Server(("127.0.0.1", 0), app.Handler,
                            max_concurrent_requests=1, read_timeout=0.2)
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        client = socket.create_connection(server.server_address, timeout=1)
        client.settimeout(1.5)
        started = time.monotonic()
        try:
            client.sendall(b"GET /api/config HTTP/1.1\r\nHost:")
            # A timeout closes the request without ever dispatching it.
            try:
                data = client.recv(1024)
            except ConnectionResetError:
                data = b""
            self.assertEqual(data, b"")
            self.assertLess(time.monotonic() - started, 1.3)
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            serving.join(timeout=2)
        self.assertFalse(serving.is_alive())

    def test_limits_reject_invalid_server_settings(self):
        with self.assertRaises(ValueError):
            app.Server(("127.0.0.1", 0), app.Handler, max_concurrent_requests=0)
        with self.assertRaises(ValueError):
            app.Server(("127.0.0.1", 0), app.Handler, read_timeout=0)


if __name__ == "__main__":
    unittest.main()
