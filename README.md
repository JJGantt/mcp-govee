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
5. Register the MCP server in Claude Code settings.

Every failure, a failed tool call included, is reported to the ops responder as `<machine>/govee-mcp`
(CLAUDE.md § Every failure is reported).

See [CLAUDE.md](CLAUDE.md) before changing any of it.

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
  slugified stable keys. A device off the account is marked `removed_at` and stays on the roster;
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
