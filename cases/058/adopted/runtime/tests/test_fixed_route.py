import io
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import urllib.response

import configure_services
from engine import llm


class FixedRouteTests(unittest.TestCase):
    def setUp(self):
        self.base = "https://formal.invalid/v1"
        self.seen = []

    def redirect(self, request):
        self.seen.append(request.full_url)
        self.assertEqual(request.full_url, self.base + "/responses")
        response = urllib.response.addinfourl(io.BytesIO(b""), {"location": "https://unused.invalid/"},
                                              request.full_url, code=302)
        response.msg = "Found"
        return response

    def test_production_formal_call_stops_at_redirect(self):
        backend = llm.ResponsesBackend.__new__(llm.ResponsesBackend)
        backend.provider = "packy"
        backend.base = self.base
        backend.key = "fixture"
        backend._client_request_id = "fixture-request"
        backend.transport = "http"
        backend.timeout = 1
        with patch("launch_gate.require_transport_binding"), \
                patch.object(urllib.request.HTTPSHandler, "https_open", side_effect=self.redirect), \
                self.assertRaises(urllib.error.HTTPError) as result:
            backend._request({"model": "fixture"})
        self.assertEqual(result.exception.code, 302)
        self.assertEqual(self.seen, [self.base + "/responses"])

    def test_project_check_stops_at_redirect(self):
        with patch.dict(configure_services.ENDPOINTS, {"packy": self.base}), \
                patch.object(urllib.request.HTTPSHandler, "https_open", side_effect=self.redirect), \
                self.assertRaises(urllib.error.HTTPError) as result:
            configure_services.send("packy", "fixture", "fixture")
        self.assertEqual(result.exception.code, 302)
        self.assertEqual(self.seen, [self.base + "/responses"])
