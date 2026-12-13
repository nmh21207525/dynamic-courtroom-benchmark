"""Offline loopback tests: delayed replies, early disconnects and total time."""
import contextlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import signal
import socket
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch

from engine import llm


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        if self.path.startswith('/disconnect'):
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        if self.path.startswith('/delayed'):
            time.sleep(0.08)
        data = b'{"output_text":"READY"}'
        self.send_response(503 if self.path.startswith('/error') else 200)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('x-request-id', 'synthetic-request-id')
        self.end_headers()
        try:
            if self.path.startswith('/drip'):
                for value in data:
                    self.wfile.write(bytes([value]))
                    self.wfile.flush()
                    time.sleep(0.06)
            else:
                if self.path.startswith('/delayed'):
                    time.sleep(0.08)
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


class HTTPDeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def backend(self, path, seconds):
        with patch.dict(os.environ, {'PACKY_API_KEY': 'synthetic-offline-credential',
                                     'LEGAL_PACKY_TRANSPORT': 'http'}):
            backend = llm.ResponsesBackend('packy', 'synthetic-model', 'high', None, timeout=seconds)
        backend.base = 'http://127.0.0.1:' + str(self.server.server_port) + path
        return backend

    def test_delayed_headers_and_body_keep_original_call_alive(self):
        backend = self.backend('/delayed', 0.5)
        started = time.monotonic()
        reply = backend._request({'input': 'synthetic'})
        self.assertEqual(reply['output_text'], 'READY')
        self.assertGreaterEqual(time.monotonic() - started, 0.15)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(backend._last_transport['response_headers']['x-request-id'], 'synthetic-request-id')
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_early_disconnect_exits_without_waiting_for_deadline(self):
        backend = self.backend('/disconnect', 0.8)
        started = time.monotonic()
        with self.assertRaises(http.client.RemoteDisconnected):
            backend._request({'input': 'synthetic'})
        self.assertLess(time.monotonic() - started, 0.3)
        self.assertEqual(backend._last_transport['exception_type'], 'RemoteDisconnected')

    def test_slow_progress_does_not_reset_total_deadline(self):
        backend = self.backend('/drip', 0.25)
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            backend._request({'input': 'synthetic'})
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 0.24)
        self.assertLess(elapsed, 0.5)
        self.assertEqual(backend._last_transport['phase'], 'response_body')

    def test_explicit_http_error_is_available_immediately(self):
        backend = self.backend('/error', 0.8)
        started = time.monotonic()
        with self.assertRaises(urllib.error.HTTPError) as caught:
            backend._request({'input': 'synthetic'})
        self.assertEqual(caught.exception.code, 503)
        self.assertEqual(json.loads(caught.exception.read())['output_text'], 'READY')
        self.assertLess(time.monotonic() - started, 0.3)

    def test_frozen_formal_default_remains_600_seconds(self):
        self.assertEqual(llm.recovery_settings()['request_timeout_seconds'], 600)


if __name__ == '__main__':
    unittest.main()
