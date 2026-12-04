"""Run from the repository root: python -m unittest mobile.test_mobile"""
import http.client
import ipaddress
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from . import MobileAccess


class SampleDesktop(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        self.server.upstream_headers = dict(self.headers)
        self.server.video = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(201)
        self.end_headers()
        self.wfile.write(b"stored")

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.server.video)


class PhoneAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.desktop = ThreadingHTTPServer(("127.0.0.1", 0), SampleDesktop)
        threading.Thread(target=self.desktop.serve_forever, daemon=True).start()
        self.addCleanup(self.desktop.server_close)
        self.addCleanup(self.desktop.shutdown)
        self.gateway = MobileAccess(self.temp.name, self.desktop.server_port, port=0)
        self.addCleanup(self.gateway.close)
        self.assertFalse(self.gateway.status()["enabled"])
        local_interface = ipaddress.IPv4Interface("127.0.0.1/8")
        self.fake_lan = patch("mobile.interfaces", return_value={"127.0.0.1": (local_interface, "test")})
        self.discovery = self.fake_lan.start()
        self.addCleanup(self.fake_lan.stop)
        self.item = self.gateway.refresh()["connections"][0]
        self.origin = "http://" + self.item["address"]
        self.cookie = ""

    def phone(self, method, path, body=None, headers=None):
        headers = dict(headers or {})
        if method == "POST":
            headers.setdefault("Origin", self.origin)
        if self.cookie:
            headers["Cookie"] = self.cookie
        netloc = urlsplit(self.item["link"])
        connection = http.client.HTTPConnection(netloc.hostname, netloc.port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=headers)
            reply = connection.getresponse()
            returned = (reply.status, reply.getheader("Set-Cookie"), reply.read())
            return returned
        finally:
            connection.close()

    def pair(self, code):
        return self.phone("POST", "/mobile/session", code, {"Content-Type": "text/plain"})

    def test_upload_readback_and_rotation(self):
        self.assertTrue(self.item["qr"].startswith("data:image/png;base64,"))
        self.assertEqual(self.phone("GET", "/connect")[0], 200)
        self.assertEqual(self.phone("GET", "/api/media")[0], 401)
        self.assertEqual(self.pair("invalid")[0], 403)
        code = parse_qs(urlsplit(self.item["link"]).fragment)["code"][0]
        status, cookie, _ = self.pair(code)
        self.assertEqual(status, 200)
        self.cookie = cookie.split(";")[0]
        sample = b"sample-video" * 60_000
        self.assertEqual(self.phone("POST", "/api/editing/upload?id=sample", sample,
                                    {"X-Workbench-Token": "test-token", "Content-Type": "application/octet-stream"})[0], 201)
        self.assertEqual(self.desktop.video, sample)
        self.assertEqual(self.desktop.upstream_headers["Origin"], f"http://127.0.0.1:{self.desktop.server_port}")
        self.assertEqual(self.desktop.upstream_headers["X-Workbench-Token"], "test-token")
        self.assertEqual(self.phone("GET", "/api/media?path=sample")[2], sample)
        for desktop_only in ("/health", "/phone", "/api/mobile/status"):
            self.assertEqual(self.phone("GET", desktop_only)[0], 403)
        self.assertEqual(self.phone("POST", "/api/mobile/rotate", b"{}")[0], 403)
        self.assertEqual(self.phone("POST", "/api/editing/upload", b"x", {"Origin": "http://unrelated.local"})[0], 403)
        self.gateway.rotate()
        self.assertEqual(self.phone("GET", "/api/media")[0], 401)
        self.assertEqual(self.pair(code)[0], 403)

    def test_refresh_after_disconnect(self):
        self.discovery.return_value = {}
        self.assertFalse(self.gateway.refresh()["enabled"])
        self.assertFalse(self.gateway.status()["connections"])


if __name__ == "__main__":
    unittest.main()
