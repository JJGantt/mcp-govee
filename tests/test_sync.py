"""The inventory sync: keys that stay with their lamp, what is marked removed, and what a bad answer may
do. Govee and Supabase are stand-ins.  Run: /opt/homebrew/bin/python3.11 tests/test_sync.py"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sync_devices as sd  # noqa: E402


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


def lamp(device, name, caps=("powerSwitch", "brightness"), kind="devices.types.light"):
    return {"device": device, "sku": "H1", "deviceName": name, "type": kind,
            "capabilities": [{"instance": c} for c in caps]}


class Sync(unittest.TestCase):
    def sync(self, lamps, rows=(), govee=None, table_status=200):
        rows = {r["key"]: {"removed_at": None, "room": "Den", "iot_topic": "t", **r} for r in rows}

        def get(url, **_k):
            if "openapi" in url:
                return govee or Resp({"code": 200, "data": lamps})
            return Resp(list(rows.values()), table_status)

        def post(_url, json=None, **_k):
            rows[json["key"]] = {**rows.get(json["key"], {}), **json}
            return Resp({})

        def patch(url, json=None, **_k):
            rows[url.rsplit("eq.", 1)[1]].update(json)
            return Resp({})
        with mock.patch.multiple(sd.httpx, get=get, post=post, patch=patch), \
             mock.patch.object(sd, "_sb", lambda extra=None: {}):
            try:
                sd.sync()
            finally:
                self.rows = rows
        return rows

    def test_only_real_lights_are_kept(self):
        rows = self.sync([lamp("d1", "Hall"), lamp("d2", "Ghost", caps=("powerSwitch",)),
                          lamp("d3", "Plug", kind="devices.types.socket")])
        self.assertEqual(list(rows), ["hall"])

    def test_same_named_lamps_keep_their_keys_in_any_order(self):
        rows = [{"key": "bulb", "device_id": "d1"}, {"key": "bulb_2", "device_id": "d2"}]
        got = self.sync([lamp("d2", "Bulb"), lamp("d1", "Bulb")], rows)
        self.assertEqual((got["bulb"]["device_id"], got["bulb_2"]["device_id"]), ("d1", "d2"))

    def test_a_renamed_lamp_keeps_its_row(self):
        got = self.sync([lamp("d1", "Reading Lamp")], [{"key": "hall", "device_id": "d1"}])
        self.assertEqual(list(got), ["hall"])
        self.assertEqual((got["hall"]["display_name"], got["hall"]["room"]), ("Reading Lamp", "Den"))

    def test_a_new_lamp_never_takes_a_live_lamps_key(self):
        got = self.sync([lamp("d9", "Hall"), lamp("d1", "Hall")], [{"key": "hall", "device_id": "d1"}])
        self.assertEqual((got["hall"]["device_id"], got["hall_2"]["device_id"]), ("d1", "d9"))

    def test_a_replacement_lamp_takes_the_key_without_the_old_topic(self):
        got = self.sync([lamp("d9", "Hall")], [{"key": "hall", "device_id": "d1"}])
        self.assertEqual((got["hall"]["device_id"], got["hall"]["iot_topic"], got["hall"]["room"]),
                         ("d9", None, "Den"))

    def test_a_lamp_off_the_account_is_marked_removed_and_kept(self):
        got = self.sync([lamp("d1", "Hall")], [{"key": "hall", "device_id": "d1"}, {"key": "old", "device_id": "d2"}])
        self.assertIsNone(got["hall"]["removed_at"])
        self.assertIsNotNone(got["old"]["removed_at"])

    def test_a_bad_answer_changes_nothing(self):
        row = [{"key": "hall", "device_id": "d1"}]
        for govee in (Resp({}, 500), Resp({"code": 401, "message": "no"}), Resp({"code": 200, "data": []})):
            with self.assertRaises(RuntimeError):
                self.sync([], row, govee=govee)
            self.assertIsNone(self.rows["hall"]["removed_at"])
        with self.assertRaises(RuntimeError):
            self.sync([lamp("d1", "Hall")], row, table_status=500)

    def test_the_second_failure_in_a_row_is_an_error(self):
        with mock.patch.object(sd, "sync", side_effect=RuntimeError("down")), self.assertLogs("govee-sync") as logs:
            streak = sd.attempt(sd.attempt(0))
        self.assertEqual([r.levelname for r in logs.records], ["WARNING", "ERROR"])
        with mock.patch.object(sd, "sync"):
            self.assertEqual(sd.attempt(streak), 0)


if __name__ == "__main__":
    unittest.main()
