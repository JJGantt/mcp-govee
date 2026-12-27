#!/usr/bin/env python3
"""Sync the Govee light inventory from the cloud API into Supabase `govee_devices`.

Pulls /user/devices, keeps real lights (type=light + a brightness capability — which drops phantom
'powerSwitch-only' ghosts), slugifies names into stable keys (deduping same-named devices), and
upserts. A device no longer on the account is marked `removed_at`, never deleted. `hidden` and `room`
(set by hand: Govee's public API has no rooms) are preserved across syncs.

Run once to seed, or with --loop on the always-on machine to refresh every ~30 min.
"""
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone

import httpx

log = logging.getLogger("govee-sync")
GOVEE_API_KEY = os.environ.get("GOVEE_API_KEY", "")
import sbauth  # noqa: E402
SUPABASE_URL = sbauth.URL
INTERVAL_S = int(os.environ.get("GOVEE_SYNC_INTERVAL_S", "1800"))


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    return s or "light"


def _sb(extra=None):
    return sbauth.headers({"Content-Type": "application/json", **(extra or {})})


def discover(existing: list) -> list:
    """The account's lights, each under the key it already has in `existing`. A lamp is known by its
    device id: renaming it, or Govee listing two same-named lamps in another order, moves no key, and
    `room`, `hidden` and `iot_topic` hang off the key."""
    r = httpx.get("https://openapi.api.govee.com/router/api/v1/user/devices",
                  headers={"Govee-API-Key": GOVEE_API_KEY, "Content-Type": "application/json"}, timeout=20)
    r.raise_for_status()
    body = r.json()
    if body.get("code") not in (None, 200):
        raise RuntimeError(f"Govee answered {body.get('code')}: {body.get('message') or body.get('msg')}")
    # The live row wins over a removed one for the same lamp.
    known = {row["device_id"]: row["key"] for row in sorted(existing, key=lambda x: not x["removed_at"])}
    lights = []
    for d in (body.get("data") or []):
        if d.get("type") != "devices.types.light":
            continue
        caps = {c.get("instance") for c in (d.get("capabilities") or [])}
        if "brightness" not in caps:          # real lights have brightness; ghosts (powerSwitch-only) don't
            continue
        lights.append(d)
    if not lights:   # an account answer with no lights would mark every one of them removed
        raise RuntimeError("Govee listed no lights; the inventory is left as it is")
    seen = {known[d["device"]] for d in lights if d["device"] in known}
    out = []
    for d in lights:
        key = known.get(d["device"])
        if key is None:
            base = key = _slug(d.get("deviceName"))
            n = 1
            while key in seen:
                n += 1
                key = f"{base}_{n}"
            seen.add(key)
        out.append({"key": key, "device_id": d["device"], "sku": d.get("sku"),
                    "display_name": d.get("deviceName")})
    return out


def sync() -> None:
    r = httpx.get(f"{SUPABASE_URL}/rest/v1/govee_devices?select=key,device_id,removed_at", headers=_sb(),
                  timeout=20)
    r.raise_for_status()
    existing = r.json()
    lights = discover(existing)
    held_by = {row["key"]: row["device_id"] for row in existing}
    now = datetime.now(timezone.utc).isoformat()
    for L in lights:   # upsert; omit `hidden` and `room` so what was set by hand is preserved
        # A key taken over by a replacement lamp drops the old lamp's topic (bin/govee-login writes it).
        new_lamp = {"iot_topic": None} if held_by.get(L["key"], L["device_id"]) != L["device_id"] else {}
        httpx.post(f"{SUPABASE_URL}/rest/v1/govee_devices?on_conflict=key",
                   headers=_sb({"Prefer": "resolution=merge-duplicates"}),
                   json={**L, **new_lamp, "removed_at": None, "updated_at": now}, timeout=20).raise_for_status()
    keys = {L["key"] for L in lights}
    for row in existing:   # a light gone from the account is marked, never deleted: only a person drops one
        if row["key"] not in keys and not row["removed_at"]:
            httpx.patch(f"{SUPABASE_URL}/rest/v1/govee_devices?key=eq.{row['key']}", headers=_sb(),
                        json={"removed_at": now}, timeout=20).raise_for_status()
    print(f"{now} synced {len(lights)} lights: {', '.join(L['key'] for L in lights)}", flush=True)


def attempt(streak: int) -> int:
    """One pass of the loop; returns the failures in a row. The first is retried by the next pass and is
    an occurrence; a second means the inventory is going stale, and is an error."""
    try:
        sync()
        return 0
    except Exception as e:  # noqa: BLE001 — the loop goes on
        level = logging.ERROR if streak else logging.WARNING
        log.log(level, "govee inventory sync failed: %s: %s", type(e).__name__, e)
        return streak + 1


if __name__ == "__main__":
    if not (GOVEE_API_KEY and sbauth.configured()):
        print("FATAL: need GOVEE_API_KEY + a Supabase login (sbauth.py)", file=sys.stderr)
        sys.exit(2)
    if "--loop" in sys.argv:
        # Its own service at the ops responder: jared-voice's beat says nothing about this process.
        import ops_report
        ops_report.install(machine=os.environ.get("OPS_MACHINE", "fly"), service="govee-sync")
        failures = 0
        while True:
            failures = attempt(failures)
            ops_report.beat(INTERVAL_S)
            time.sleep(INTERVAL_S)
    else:
        sync()
