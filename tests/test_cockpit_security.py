import base64
import http.client
import tempfile
import threading
import unittest
from pathlib import Path

from fleet_hub.cockpit import CockpitServer, _cockpit_password
from fleet_hub.db import FleetDB


class TestCockpitSecurity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        server = CockpitServer(FleetDB(root / "fleet.sqlite"), root, port=0)
        self.port = server.port
        self.path = root / "cockpit.password"
        self.password = self.path.read_text()
        value = base64.b64encode(f"quotapilot:{self.password}".encode()).decode()
        self.headers = {"Authorization": "Basic " + value}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)

    def status(self, method, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(method, "/api/health", headers=headers)
            return conn.getresponse().status
        finally:
            conn.close()

    def test_authenticated_health(self):
        self.assertEqual(self.status("GET", {}), 401)
        self.assertEqual(self.status("POST", {}), 401)
        self.assertEqual(self.status("GET", self.headers), 200)
        self.assertEqual(self.status("GET", dict(self.headers, Host="example.invalid")), 403)
        headers = dict(self.headers, Origin=f"http://localhost:{self.port}0")
        headers["Content-Type"] = "application/json"
        self.assertEqual(self.status("POST", headers), 403)

    def test_body_limits(self):
        for key, value, expected in [
            ("Content-Length", "-1", 400),
            ("Content-Length", "65537", 413),
            ("Transfer-Encoding", "chunked", 400),
        ]:
            with self.subTest(key=key, value=value):
                self.assertEqual(self.status("POST", {**self.headers, key: value}), expected)

    def test_password_permissions_and_reuse(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(_cockpit_password(self.path), self.password)
        self.path.chmod(0o644)
        with self.assertRaises(PermissionError):
            _cockpit_password(self.path)
