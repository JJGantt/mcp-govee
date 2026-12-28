"""The shared HTTP server: the token gate, the health route, the Host check and the listChanged
capability.  Run: /opt/homebrew/bin/python3.11 tests/test_serve_http.py
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["GOVEE_MCP_TOKEN"] = "test-token"
os.environ.setdefault("GOVEE_API_KEY", "x")

import ops_report  # noqa: E402

ops_report._off = True  # a test's failures are not the service's: nothing here goes to the live responder
import serve_http  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
HDR = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
AUTH = {"authorization": "Bearer test-token"}


class ServeHttp(unittest.TestCase):
    # The SDK's session manager runs once per process, so the whole class shares one app.
    @classmethod
    def setUpClass(cls):
        serve_http.TOKEN = "test-token"
        cls.client = TestClient(serve_http.build_app(), base_url=f"http://127.0.0.1:{serve_http.PORT}")
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def test_refuses_without_the_token(self):
        self.assertEqual(self.client.post("/mcp", json=INIT, headers=HDR).status_code, 401)
        self.assertEqual(self.client.get("/healthz").status_code, 401)
        self.assertEqual(self.client.post("/mcp", json=INIT, headers={**HDR, "authorization": "Bearer no"}).status_code, 401)

    def test_health_answers_with_the_token(self):
        r = self.client.get("/healthz", headers=AUTH)
        self.assertEqual((r.status_code, r.text), (200, "ok"))

    def test_initialize_advertises_tools_list_changed(self):
        r = self.client.post("/mcp", json=INIT, headers={**HDR, **AUTH})
        self.assertEqual(r.status_code, 200)
        self.assertIn('"tools":{"listChanged":true}', r.text)
        self.assertTrue(r.headers.get("mcp-session-id"))

    def test_refuses_a_foreign_host_header(self):
        r = self.client.post("/mcp", json=INIT, headers={**HDR, **AUTH, "host": "evil.example"})
        self.assertEqual(r.status_code, 421)


if __name__ == "__main__":
    unittest.main()
