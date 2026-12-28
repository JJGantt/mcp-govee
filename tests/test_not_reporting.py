"""govee_mcp started by an interpreter without ops_report: the responder is told, and the lights still load.
Run: /opt/homebrew/bin/python3.11 tests/test_not_reporting.py"""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO = str(Path(__file__).resolve().parent.parent)
START = "import sys; sys.modules['ops_report'] = None; import govee_mcp; print('loaded')"


class NotReporting(unittest.TestCase):
    def setUp(self):
        self.got = got = []

        class Responder(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                got.append((self.path, self.headers["Authorization"], body))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), Responder)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_port}"
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name

    def start(self, **env):
        base = {"PATH": os.environ["PATH"], "HOME": self.home, "GOVEE_API_KEY": "x", "PYTHONPATH": os.pathsep.join(sys.path)}
        return subprocess.run([sys.executable, "-c", START], cwd=REPO, env={**base, **env}, capture_output=True,
                              text=True, timeout=60)

    def test_the_responder_is_told_once_past_one_that_is_down(self):
        r = self.start(OPS_URLS=f"http://127.0.0.1:9,{self.url}", OPS_TOKEN="t", OPS_MACHINE="mac")
        self.assertEqual((r.returncode, r.stdout), (0, "loaded\n"), r.stderr)
        self.assertEqual(len(self.got), 1)
        path, auth, [item] = self.got[0]
        self.assertEqual((path, auth, item["machine"], item["service"]), ("/error", "Bearer t", "mac", "govee-mcp"))
        self.assertIn("ops_report is not installed", item["message"])

    def test_the_host_file_configures_it(self):
        conf = Path(self.home) / ".config" / "ops"
        conf.mkdir(parents=True)
        (conf / "env").write_text(f"OPS_URLS={self.url}\nOPS_TOKEN=t\n")
        self.start(OPS_MACHINE="pi")
        self.assertEqual([i[2][0]["machine"] for i in self.got], ["pi"])

    def test_code_that_only_claims_to_be_fly_sends_nothing_and_neither_does_an_unconfigured_host(self):
        self.start(OPS_URLS=self.url, OPS_TOKEN="t", OPS_MACHINE="fly")
        self.assertEqual(self.start(OPS_MACHINE="mac").stdout, "loaded\n")
        self.assertEqual(self.got, [])


if __name__ == "__main__":
    unittest.main()
