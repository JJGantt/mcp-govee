#!/usr/bin/env python3
"""Serve the Govee MCP over HTTP: one copy per machine, shared by every Claude session on it.

Over stdio each session started its own copy (about 40 MB each, times every open session). Here
one long-running process under launchd (Mac) or systemd (Pi) serves them all, and each session's
`~/.claude.json` entry points at it:

    {"type": "http", "url": "http://127.0.0.1:27192/mcp",
     "headers": {"Authorization": "Bearer <GOVEE_MCP_TOKEN from .env-govee>"}}

It listens on 127.0.0.1 only, since every caller is a session on the same machine, and still
requires the bearer token, so nothing else on the machine drives the lights by accident.

A restart forgets every MCP session; Claude Code answers the 404 by initializing again and
retrying the call, so restarting this (a deploy, a crash) never breaks an open session.

    GOVEE_MCP_TOKEN=<token> python serve_http.py
"""

import os
import secrets
import sys
import threading
import time
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env-govee")

import govee_mcp  # noqa: E402  (installs the ops reporter first thing, as service govee-mcp)
import uvicorn  # noqa: E402
from mcp.server.lowlevel.server import NotificationOptions  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402
from starlette.middleware.base import BaseHTTPMiddleware  # noqa: E402
from starlette.responses import JSONResponse, PlainTextResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402

PORT = int(os.environ.get("GOVEE_MCP_PORT", 27192))
TOKEN = os.environ.get("GOVEE_MCP_TOKEN", "")
BEAT_S = 60

try:
    import ops_report as ops
except ImportError:
    ops = None


class BearerAuth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        header = request.headers.get("authorization", "")
        offered = header[7:] if header.lower().startswith("bearer ") else ""
        if not secrets.compare_digest(offered, TOKEN):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


async def healthz(_request):
    return PlainTextResponse("ok")


def beat_loop() -> None:
    """Beats only while the server answers on its port, so a process that is up but not serving is
    silent at the responder rather than reported healthy."""
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/healthz",
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    time.sleep(5)
    while True:
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                if r.status == 200 and ops:
                    ops.beat(BEAT_S)
        except Exception as e:  # noqa: BLE001
            govee_mcp.log.error("govee-mcp is not answering on its own port %s: %s", PORT, e)
        time.sleep(BEAT_S)


def build_app():
    """The ASGI app: the MCP endpoint at /mcp and /healthz, both behind the bearer token."""
    mcp = govee_mcp.mcp
    # Advertise tools.listChanged, as the stdio entry point does, so list_lights can tell a session
    # the roster changed (it goes out on the session's GET stream).
    low = mcp._mcp_server
    if not getattr(low, "_tools_changed_patched", False):
        base = low.create_initialization_options
        low.create_initialization_options = lambda *a, **k: base(NotificationOptions(tools_changed=True))
        low._tools_changed_patched = True
    mcp.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[f"127.0.0.1:{PORT}", f"localhost:{PORT}"],
        allowed_origins=["*"])
    app = mcp.streamable_http_app()
    app.router.routes.append(Route("/healthz", healthz, methods=["GET"]))
    app.add_middleware(BearerAuth)
    return app


def main() -> int:
    if not TOKEN:
        print("GOVEE_MCP_TOKEN is unset: refusing to serve unauthenticated", file=sys.stderr)
        return 2
    app = build_app()
    threading.Thread(target=beat_loop, name="ops-beat", daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
