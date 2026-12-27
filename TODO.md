# Open work

- **The Fly copies are made at deploy time**, so a change here reaches them only when voice-pipeline deploys:
  `govee_mcp.py` through `fly-worker/deploy.sh` (`jared-voice-worker`), `sync_devices.py` through
  `server/` (`jared-voice`). The LAN read-back and the `fly/govee-sync` heartbeat are not on Fly until then.
- Nothing runs the tests after a push.
