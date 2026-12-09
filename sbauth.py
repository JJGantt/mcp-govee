"""Supabase request headers for this package.

Where it runs as its own service (the MCP on the Mac and the Pi, govee-login), it signs in as the
`govee` service user (data-layer README § Service logins): .env-govee holds SUPABASE_PUBLISHABLE_KEY,
SUPABASE_SVC_EMAIL and SUPABASE_SVC_PASSWORD, and that user reaches only govee_devices. Inside the
jared-voice image, which copies sync_devices.py and holds the service key for its own work, SUPABASE_KEY
is used as is. The access token lasts an hour; headers() signs in again a few minutes before it ends,
so a long-running MCP keeps working.
"""
import os
import time

import httpx

URL = os.environ.get("SUPABASE_URL", "https://felyggqjjhltwokdfhop.supabase.co").rstrip("/")
_token = {"value": None, "until": 0.0}


def configured() -> bool:
    return bool(os.environ.get("SUPABASE_SVC_EMAIL") or os.environ.get("SUPABASE_KEY"))


def headers(extra: dict | None = None) -> dict:
    svc_email = os.environ.get("SUPABASE_SVC_EMAIL")
    if svc_email:
        pub = os.environ["SUPABASE_PUBLISHABLE_KEY"]
        if time.time() > _token["until"]:
            r = httpx.post(f"{URL}/auth/v1/token", params={"grant_type": "password"},
                           headers={"apikey": pub, "Content-Type": "application/json"},
                           json={"email": svc_email, "password": os.environ["SUPABASE_SVC_PASSWORD"]}, timeout=15)
            r.raise_for_status()
            body = r.json()
            _token["value"] = body["access_token"]
            _token["until"] = time.time() + int(body.get("expires_in", 3600)) - 300
        h = {"apikey": pub, "Authorization": f"Bearer {_token['value']}"}
    else:
        key = os.environ.get("SUPABASE_KEY", "")
        h = {"apikey": key, "Authorization": f"Bearer {key}"}
    return {**h, **(extra or {})}
