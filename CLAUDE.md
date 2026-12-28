# Working in govee-mcp

## The light list comes from Supabase, not from `.env-govee`

`_load_lights()` reads `govee_devices` (rows where `hidden` is false) and only falls back to
`GOVEE_LIGHT_*` env vars when no Supabase login is configured (`sbauth.py`) or the read fails. So a new lamp appears by
running `sync_devices.py`, not by editing the env file — and hiding one is the `hidden` column, which
`sync_devices.py` deliberately preserves across syncs.

`list_lights` re-reads the inventory every call, and a command naming a light the server does not
know re-reads it once before refusing, so a newly synced lamp works without a restart. A lamp hidden
after start stays controllable by name until the server restarts.

The shared server (README § Shared server) gets no environment from its caller, so the Mac's `.env-govee` (and the Pi's)
must hold the `govee` service login: `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SVC_EMAIL`,
`SUPABASE_SVC_PASSWORD` (data-layer README § Service logins; that user reaches only `govee_devices`, read
and update). `sbauth.py` uses the login when it is set and otherwise a `SUPABASE_KEY` from the
environment, which is how the copy of `sync_devices.py` inside jared-voice runs. Without either the
server silently serves the stale `GOVEE_LIGHT_*` lines.

## The roster is in the tool schema, so nobody lists lights before acting

`ReportingFastMCP.list_tools` writes every light (key, Govee name, room, and "no longer on the Govee
account" for a `removed_at` row) into the `light` parameter's description and `enum`, and the rooms
into `room`'s `enum`. The server advertises `tools.listChanged`, and `list_lights` sends
`tools/list_changed` when the re-read inventory differs, so a running session picks up a new or moved
light without restarting. A name still matches loosely after that (`_norm`: case, spaces, underscores
and punctuation removed, against the key or the Govee name), for clients that do not enforce an enum;
the match is exact after normalising, never a nearest guess.

Rooms are the `room` column of `govee_devices`, set by hand: Govee's public API (`/user/devices`)
returns no room, and the app's rooms are only behind the Govee account login, which nothing here has.
`sync_devices.py` never writes `room` or `hidden`, and marks a light that leaves the account
`removed_at` rather than deleting it.

`set_light` is one call for any mix of power, brightness and color or kelvin, on a light or a room.
Govee takes one setting per command (LAN and cloud), so it fans out: `power on` first, the other
settings at once (a cloud command takes about 5s, so in sequence a room took 11s; together 5.6s), and
every light in parallel. It never sends power unasked, because each extra command is another cloud
round trip.

## Transport is IoT first, then LAN, then the cloud

The IoT channel is the one the Govee app uses: AWS IoT MQTT with a client certificate from the account
login (`bin/govee-login`; Govee emails a code the first time a client id signs in, and answers the
login with status 454 until it is given). A command is confirmed only by the lamp's own reply on the
account topic. A lamp stamps EVERY reply with the newest transaction id it was sent, so two commands in
flight to one lamp both come back under the second's id: replies are matched by lamp and command
(`turn` is answered with a `status`), never by transaction id. Any IoT failure (no answer in 3s, no
credentials, a dropped connection) is logged as a warning and the command goes on by LAN or cloud, so a
broken IoT channel shows up at the responder as a count, while the lights still work slowly. A connect
that fails (expired credentials, no network, no `paho-mqtt`) is an error, and is not tried again for
`IOT_RETRY_S`, so each command does not wait 10s for it.

Where the credentials are: `GOVEE_IOT_JSON` (the JSON itself; the Fly worker's secret, passed through by
the worker's `mcp_servers`), else `GOVEE_IOT_FILE`, else `~/.config/govee/iot.json` (the Mac, the Pi).
Each lamp's topic is `govee_devices.iot_topic`, written by `bin/govee-login`; a lamp without one
(the Bookshelf H617A has none) skips IoT.

## The LAN half only works from home

When IoT does not answer, each command multicasts a scan (`239.255.255.250:4001`, replies on `:4002`) and, if the lamp answers,
sends straight to `<device_ip>:4003` — no rate limit, immune to a Govee cloud outage. UDP carries no
acknowledgement, so the lamp is read back (`devStatus`) and the command counts only once its state shows
it; otherwise the same setting goes by the cloud. All LAN answers arrive on one port, so reads take turns
(`_lan_recv`). The cloud REST API is the fallback for when the lamp doesn't answer.

Two consequences worth knowing before debugging "it's slow" or "it doesn't work":

- The process has to be on the same network as the lamp and able to receive UDP on 4002. A host that
  never is sets `GOVEE_LAN=0`, which skips the scan: otherwise every command spends ~1.2s waiting
  for a scan that cannot be answered before it reaches the cloud. The `jared-voice-worker` Fly app
  sets it in its Dockerfile.
- LAN control is a per-lamp setting in the Govee app. A lamp with it off silently uses the cloud.
  The Floor Lamp (H6072) answers a LAN scan from the Pi and the Mac, though a single scan from the
  Pi sometimes misses it. The three H6008 bulbs (Closet, both Bedroom ceiling) answer from neither
  machine, with LAN Control on in the app, so without IoT they go through the cloud.

## Cloud state is an echo, not a reading

For these lamps the cloud's `/device/state` power and brightness are the last value commanded: send
brightness 60 and the next read says 60, whether or not the bulb changed. A light that missed a
command therefore reads as obeying it. `list_lights` labels cloud lines "last commanded, not
measured" and a cloud command says it was accepted, not confirmed, so the caller does not report
either as what the light is doing. Only a LAN `devStatus` reply is a real reading.

## The cloud is slow, and its failures must carry a message

The Govee cloud regularly takes several seconds to answer a command. Calls go through
`_cloud_post`, with a 15s timeout and one retry on a timeout or connection failure. httpx's default
5s timeout is too short, and its `ReadTimeout` has an empty message — a tool that lets it escape fails
as a bare `Error executing tool set_color:` with nothing to say why. Every cloud failure, a rejected
command included, raises `GoveeError` naming what went wrong, so the caller sees a real error rather
than a success-shaped string.

The one rejection that is not an error is `Device is offline` (`DeviceOffline`): the lamp is unpowered,
off its Wi-Fi, or a bulb that was taken out but is still on the account, and nothing here can fix
that. `set_light` skips that light's remaining settings, says so in its answer, and logs one WARNING
per light (`set_light <name>: the Govee cloud says the light is offline`), which ops_report sends as
an occurrence counted against its watch.

## Fly runs copies, and they are not this checkout

`voice-pipeline/fly-worker/deploy.sh` copies `govee_mcp.py` into the `jared-voice-worker` image — the
voice worker that claims requests first, so it is the copy that answers most light commands.
`voice-pipeline/server/assemble.sh` copies `sync_devices.py` into the `jared-voice` image. A change
here does not reach Fly until the app is redeployed with that script. The sync loop there reports and beats
as `fly/govee-sync`: one failed pass is an occurrence, the second in a row an error.

## Secrets

The IoT credentials (`iot.json`: login token, certificate and private key) are the Govee account's;
see § Transport for where each machine keeps them, and re-run `bin/govee-login` then copy them on if the
account password changes.

`GOVEE_API_KEY` lives in the gitignored `.env-govee` (template: `.env.example`). Without it the LAN
path still works and the cloud fallback does not — so an expired key looks like "some lights work".

## Every failure is reported to the ops responder

`govee_mcp.py` installs the `ops-report` package (`JJGantt/ops-report`, the tag in `requirements.txt`)
as `<machine>/govee-mcp` before anything else, so logging at ERROR and anything uncaught reach the
ops responder (health/responder). The machine is `OPS_MACHINE`, else `fly` when `FLY_APP_NAME` is set,
else `mac` or `pi` by platform. An interpreter without the package still serves the lights and posts that
one fact to the responder itself, once a start (`_say_not_reporting`). Nothing may print to stdout: it is the MCP transport.

- Every failed tool call is logged at ERROR by `ReportingFastMCP.call_tool`, a caller's mistake
  included (unknown light or room, bad colour, arguments that fail validation, an unknown tool). A
  model using a tool wrongly is an incident on purpose, even when it recovers on the retry: the
  question is why it got it wrong, and a tally never asks it. The SDK turns all of those into an
  isError result without logging anything, so without the override they vanish. A refusal therefore
  raises rather than returning text, which also makes it isError.
- A lamp whose cloud state cannot be read is still listed as "state unavailable", and logged at ERROR.
- A failed `govee_devices` read (falling back to `GOVEE_LIGHT_*`) and an empty inventory are errors.
- A cloud retry is a WARNING, which the reporter sends as an occurrence.

The package is installed into the interpreter that runs the server: `/opt/homebrew/bin/python3.11` on
the Mac (the `com.jaredgantt.govee-mcp` job and the voice worker's `GOVEE_PY`), the image's `python3` on Fly (the voice
worker's own requirements carry it). An interpreter without it still serves the lights and says
`not reporting` once on stderr.
