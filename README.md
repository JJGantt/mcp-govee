# govee-mcp

MCP server for controlling Govee smart lights. Turn lights on/off, set brightness, color, and color temperature via Claude.

## Overview

**govee-mcp** is a FastMCP server that controls Govee lights **LAN-first, with the cloud REST API as
a fallback** — a local command is ~10ms, has no rate limit, and survives a Govee cloud outage.

The device inventory lives in Supabase `govee_devices`, synced from the Govee account by
`sync_devices.py`. `GOVEE_LIGHT_*` env vars are the fallback for when Supabase is unreachable.

## Setup

1. `pip install -r requirements.txt` into the interpreter that will run the server (on the Mac,
   `/opt/homebrew/bin/python3.11`).
2. Copy `.env.example` → `.env-govee` and add `GOVEE_API_KEY` (needed for the cloud fallback and for
   `sync_devices.py`).
3. Seed the inventory: `python sync_devices.py` (or `--loop` on an always-on machine to refresh every
   ~30 min — the `jared-voice` Fly app does this).
4. Register the MCP server in Claude Code settings.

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

- `govee_mcp.py` — single-file FastMCP server. LAN: multicast scan to `239.255.255.250:4001`,
  replies on `:4002`, commands to `<device_ip>:4003`, with a 30s cache of each discovered IP.
  Cloud fallback: Govee's `/router/api/v1/device/control`.
- `sync_devices.py` — pulls `/user/devices` into Supabase `govee_devices`, keeping only real lights
  (a `light` type with a brightness capability, which drops `powerSwitch`-only ghosts) under
  slugified stable keys. A device off the account is marked `removed_at` and stays on the roster;
  `hidden` and `room` survive a sync.

## Related

- **Lights Control:** [home_control](https://github.com/JJGantt/home_control) — Voice/multi-device home automation
