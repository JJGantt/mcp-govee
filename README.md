# govee-mcp

MCP server for controlling Govee smart lights. Turn lights on/off, set brightness, color, and color temperature via Claude.

## Overview

**govee-mcp** is a FastMCP server that controls Govee lights over the **Govee app's own IoT channel**
(AWS IoT MQTT, about 0.4s per command including the lamp's acknowledgement), then the LAN, then the
public cloud REST API (about 5s, unconfirmed) as the last fallback.

The device inventory lives in Supabase `govee_devices`, synced from the Govee account by
`sync_devices.py`. `GOVEE_LIGHT_*` env vars are the fallback for when Supabase is unreachable.

## Setup

1. `pip install -r requirements.txt` into the interpreter that will run the server (on the Mac,
   `/opt/homebrew/bin/python3.11`).
2. Copy `.env.example` → `.env-govee` and add `GOVEE_API_KEY` (needed for the cloud fallback and for
   `sync_devices.py`).
3. Sign in once for the IoT channel: `bin/govee-login` (email, password, then the code Govee emails).
   It writes `~/.config/govee/iot.json` (mode 600) and each lamp's topic to `govee_devices.iot_topic`.
   Every other machine gets the same credentials: the Fly worker as the secret `GOVEE_IOT_JSON`, the
   Pi as its own `~/.config/govee/iot.json`.
4. Seed the inventory: `python sync_devices.py` (or `--loop` on an always-on machine to refresh every
   ~30 min — the `jared-voice` Fly app does this).
5. Run the shared server and register it (§ Shared server).

Every failure, a failed tool call included, is reported to the ops responder as `<machine>/govee-mcp`
(CLAUDE.md § Every failure is reported).

See [CLAUDE.md](CLAUDE.md) before changing any of it.

## Shared server

Sessions do not start their own copy. `serve_http.py` serves the same tools over streamable HTTP on
`127.0.0.1:27192`, one long-running process per machine that every session shares, behind the bearer
token `GOVEE_MCP_TOKEN` in `.env-govee` (generate one with
`python3 -c 'import secrets;print(secrets.token_urlsafe(32))'`). It reports as `<machine>/govee-mcp`
and beats every 60s while its own `/healthz` answers.

- Mac: launchd `com.jaredgantt.govee-mcp` from `launchd/` (copy it to `~/Library/LaunchAgents`, then
  `launchctl bootstrap gui/$(id -u)` it), log `~/Library/Logs/govee-mcp.log`.
- Registration, user scope:
  `claude mcp add-json -s user govee-lights '{"type":"http","url":"http://127.0.0.1:27192/mcp","headers":{"Authorization":"Bearer <GOVEE_MCP_TOKEN>"}}'`.
- A change to the code reaches sessions when the job restarts
  (`launchctl kickstart -k gui/$(id -u)/com.jaredgantt.govee-mcp`). Open sessions are not broken by it:
  Claude Code answers the restarted server's 404 by initializing again and retrying the call.
- The voice worker still starts its own stdio copy (`govee_mcp.py`), as before.

Tests: `/opt/homebrew/bin/python3.11 tests/test_serve_http.py` (the token gate, `/healthz`, the Host
check, the `listChanged` capability), `tests/test_lights.py` (which channel a command takes, what counts as
confirmed, names and rooms) and `tests/test_sync.py` (the inventory sync).

## MCP Tools

| Tool | Parameters | Purpose |
|------|-----------|---------|
| `set_light(light \| room, power?, brightness?, color? \| kelvin?)` | a light or a room, then any of: "on"/"off", 1-100, a color spec, 2000-9000K | Change a light, or every light in a room, in one call |
| `list_lights()` | — | Each light's current state; also refreshes the roster |

Every light's key, name and room is written into `set_light`'s `light` parameter (with an `enum`),
and the rooms into `room`, so the caller acts without listing first. A name matches in any case and
with spaces, underscores or punctuation dropped (`Ceiling 1` is `ceiling1`).

## Color Specifications

Colors can be specified as:
- **Names:** `red`, `blue`, `green`, `purple`, `orange`, `pink`, `cyan`, `white`, `warm white`, `yellow`, `teal`, `lavender`, `coral`, `lime`, `gold`, `indigo`, `magenta`
- **Hex:** `#FF0000`
- **RGB:** `255,0,0`

## Architecture

- `govee_mcp.py` — single-file FastMCP server. IoT: one MQTT connection per process, opened on first
  use, publishing to the lamp's topic and waiting up to 3s for its answer on the account topic. LAN: multicast scan to `239.255.255.250:4001`,
  replies on `:4002`, commands to `<device_ip>:4003`, with a 30s cache of each discovered IP.
  Cloud fallback: Govee's `/router/api/v1/device/control`.
- `sync_devices.py` — pulls `/user/devices` into Supabase `govee_devices`, keeping only real lights
  (a `light` type with a brightness capability, which drops `powerSwitch`-only ghosts) under
  stable keys: a slug of the name when first seen, kept by device id from then on. A device off the account is marked `removed_at` and stays on the roster;
  `hidden` and `room` survive a sync.

## Timers saved on the bulbs

The H6008 bulbs keep on/off timers on the bulb itself, set from the Govee app; nothing in the public
API shows them. Over IoT they are visible in a `status` reply (`type` 0) as the BLE packet
`aa 23 ff` + four 4-byte slots `[flags, hour, minute, repeat]` (flags bit 7 = enabled, bit 0 = turns
on rather than off; an empty slot reads `00 00 00 80`). A slot is cleared with the command `ptReal`,
`{"command": [base64 of 33 23 <slot> 00 00 00 80, zero-padded to 19 bytes, then the XOR of those 19
as byte 20]}`; read the status again to confirm. Writing all four slots in one `33 23 ff …` packet
is acknowledged and changes nothing.

## Related

- **Lights Control:** [home_control](https://github.com/JJGantt/home_control) — Voice/multi-device home automation
