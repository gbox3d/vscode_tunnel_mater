import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from tunnel_master.settings import Settings
from tunnel_master.web import make_server


class FakeManager:
    def __init__(self):
        self.actions = []

    def status(self):
        return {"state": "healthy", "name": "ubuntu-test", "detail": "연결됨"}

    def action(self, name):
        self.actions.append(name)
        return self.status()


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(Path(self.temp.name))
        self.manager = FakeManager()
        self.server = make_server(self.settings, manager=self.manager, port=0, token="test-private-key")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, path, method="GET", body=None, **headers):
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        client.request(method, path, body=body, headers=headers)
        response = client.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        client.close()
        return result

    def authenticated(self, **headers):
        return {"Authorization": "Bearer test-private-key", **headers}

    def test_static_has_no_secrets_and_security_headers(self):
        code, headers, body = self.request("/")
        self.assertEqual(code, 200)
        self.assertNotIn(b"test-private-key", body)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.request("/../settings.py")[0], 404)

    def test_status_requires_authentication(self):
        self.assertEqual(self.request("/api/status")[0], 401)
        code, _, body = self.request("/api/status", **self.authenticated())
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["name"], "ubuntu-test")

    def test_host_rebinding_and_cross_origin_are_denied(self):
        self.assertEqual(self.request("/api/status", **self.authenticated(Host="evil.example"))[0], 403)
        self.assertEqual(self.request("/api/status", **self.authenticated(Origin="https://evil.example"))[0], 403)

    def test_mutation_needs_origin_and_json_and_allowlisted_action(self):
        body = json.dumps({"action": "restart"})
        headers = self.authenticated(**{"Content-Type": "application/json"})
        self.assertEqual(self.request("/api/action", "POST", body, **headers)[0], 403)
        headers["Origin"] = f"http://127.0.0.1:{self.server.server_port}"
        self.assertEqual(self.request("/api/action", "POST", body, **headers)[0], 200)
        self.assertEqual(self.manager.actions, ["restart"])
        for invalid in ({"action": "shell"}, {"action": "stop", "unit": "another.service"}, []):
            self.assertEqual(self.request("/api/action", "POST", json.dumps(invalid), **headers)[0], 400)
        self.assertEqual(self.manager.actions, ["restart"])

    def test_settings_token_is_private_stable_and_lock_serializes(self):
        first = self.settings.web_token()
        self.assertEqual(first, self.settings.web_token())
        self.assertEqual((self.settings.config_dir / "web-token").stat().st_mode & 0o777, 0o600)
        with self.settings.operation_lock():
            with self.assertRaises(RuntimeError):
                with self.settings.operation_lock():
                    self.fail("second writer acquired lock")


if __name__ == "__main__":
    unittest.main()
