"""set_light and its channels: which way a command goes, and what counts as the lamp having obeyed.

IoT, the LAN sockets and the Govee cloud are stand-ins; the choices between them are the real code.
Run: /opt/homebrew/bin/python3.11 tests/test_lights.py"""
import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("GOVEE_API_KEY", "x")
import ops_report  # noqa: E402

ops_report._off = True  # a test's failures are not the service's: nothing here goes to the live responder
with mock.patch.dict(os.environ, {"GOVEE_LIGHT_LAMP": "H1,dev1,Floor Lamp"}):
    import govee_mcp as g  # noqa: E402

OK = {"code": 200}


def light(name, room=None, topic=None, device=None):
    return {"sku": "H1", "device": device or name, "name": name, "room": room, "removed": False, "topic": topic}


class Lamp:
    """A lamp on the LAN: `obeys` False ignores commands, `answers` False never sends its state."""

    def __init__(self, obeys=True, answers=True):
        self.obeys, self.answers, self.got = obeys, answers, []
        self.state = {"onOff": 0, "brightness": 1, "color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": 0}

    def send(self, _ip, msg):
        cmd, data = msg["msg"]["cmd"], msg["msg"]["data"]
        self.got.append(cmd)
        if self.obeys:
            self.state.update({"turn": lambda: {"onOff": data["value"]},
                               "brightness": lambda: {"brightness": data["value"]},
                               "colorwc": lambda: data}[cmd]())

    def status(self, _ip, _timeout=1.0):
        return dict(self.state) if self.answers else None


class Base(unittest.TestCase):
    def setUp(self):
        self.cloud = []
        self.cloud_answer = OK

        async def control(_sku, device, _type, instance, value):
            self.cloud.append((device, instance, value))
            return self.cloud_answer
        self.patch(g, "_cloud_control", control)
        self.patch(g, "_load_lights", lambda: {})
        self.patch(g.time, "sleep", lambda _s: None)
        self.on_lan(None)
        self.lights(lamp=light("Floor Lamp"))

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def lights(self, **kw):
        g.LIGHTS.clear()
        g.LIGHTS.update(kw)

    def on_lan(self, lamp):
        self.patch(g, "LAN_ENABLED", True)
        self.patch(g, "_resolve_lan_ip_blocking", lambda _d: "10.0.0.9" if lamp else None)
        if lamp:
            self.patch(g, "_lan_send_blocking", lamp.send)
            self.patch(g, "_lan_status_blocking", lamp.status)

    def iot(self, unavailable=None, send=None):
        async def why():
            return unavailable

        async def answer(*_a):
            return {}
        self.patch(g.IOT, "unavailable", why)
        self.patch(g.IOT, "send", send or answer)

    def set(self, **kw):
        return asyncio.run(g.set_light(**kw))


class Channels(Base):
    def test_iot_answer_is_confirmed_and_nothing_else_is_sent(self):
        self.lights(lamp=light("Floor Lamp", topic="t"))
        self.iot()
        self.assertIn("confirmed by the lamp", self.set(light="lamp", power="on"))
        self.assertEqual(self.cloud, [])

    def test_iot_failures_fall_through_and_the_light_is_still_set(self):
        async def silent(*_a):
            raise g.GoveeError("no answer")
        for kw in ({"send": silent}, {"unavailable": "connect failed"}):
            self.cloud.clear()
            self.lights(lamp=light("Floor Lamp", topic="t"))
            self.iot(**kw)
            with self.assertLogs("govee-mcp", "WARNING"):
                out = self.set(light="lamp", power="on")
            self.assertEqual(self.cloud, [("Floor Lamp", "powerSwitch", 1)])
            self.assertIn("not confirmed", out)

    def test_lan_is_confirmed_by_reading_the_lamp_back(self):
        lamp = Lamp()
        self.on_lan(lamp)
        for kw in ({"power": "on"}, {"brightness": 40}, {"color": "red"}, {"kelvin": 2700}, {"power": "off"}):
            self.assertIn("via LAN, confirmed by the lamp", self.set(light="lamp", **kw))
        self.assertEqual(self.cloud, [])

    def test_a_lamp_that_does_not_obey_or_answer_on_the_lan_gets_the_cloud(self):
        for lamp in (Lamp(obeys=False), Lamp(answers=False)):
            self.cloud.clear()
            self.on_lan(lamp)
            with self.assertLogs("govee-mcp", "WARNING"):
                out = self.set(light="lamp", brightness=40)
            self.assertEqual(self.cloud, [("Floor Lamp", "brightness", 40)])
            self.assertIn("not confirmed", out)

    def test_a_cloud_rejection_says_failed_and_is_reported(self):
        self.cloud_answer = {"code": 400, "message": "bad"}
        with self.assertLogs("govee-mcp", "ERROR"):
            self.assertIn("FAILED", self.set(light="lamp", power="on"))

    def test_an_offline_light_skips_the_rest_and_is_one_occurrence(self):
        self.cloud_answer = {"code": 400, "msg": "Device is offline"}
        with self.assertLogs("govee-mcp", "WARNING") as logs:
            out = self.set(light="lamp", power="on", brightness=50, color="red")
        self.assertEqual(len(self.cloud), 1)
        self.assertEqual([r.levelname for r in logs.records], ["WARNING"])
        self.assertEqual(out.count("FAILED"), 3)


class IotConnect(unittest.TestCase):
    def test_a_failed_connect_never_raises_and_is_not_retried_at_once(self):
        iot, tries = g._Iot(), []

        def connect():
            tries.append(1)
            raise OSError("certificate expired")
        iot._connect_blocking = connect

        async def go():
            with self.assertLogs("govee-mcp", "ERROR"):
                first = await iot.unavailable()
            return first, await iot.unavailable()
        first, second = asyncio.run(go())
        self.assertIn("certificate expired", first)
        self.assertEqual(first, second)
        self.assertEqual(len(tries), 1)

    def test_a_dropped_connection_is_unavailable_until_it_is_back(self):
        iot = g._Iot()
        iot.client, iot.connected = object(), g.threading.Event()
        self.assertIsNotNone(asyncio.run(iot.unavailable()))
        iot.connected.set()
        self.assertIsNone(asyncio.run(iot.unavailable()))


class Requests(Base):
    def test_a_room_sets_every_light_in_it_and_no_other(self):
        self.lights(a=light("A", "Bedroom"), b=light("B", "Bedroom"), c=light("C", "Hall"))
        self.set(room="bedroom", power="off")
        self.assertEqual(sorted(d for d, _i, _v in self.cloud), ["A", "B"])

    def test_power_on_goes_first_and_off_ignores_the_rest(self):
        self.set(light="lamp", power="on", brightness=30)
        self.assertEqual(self.cloud[0][1], "powerSwitch")
        self.cloud.clear()
        self.set(light="lamp", power="off", brightness=30, color="red")
        self.assertEqual([(i, v) for _d, i, v in self.cloud], [("powerSwitch", 0)])

    def test_power_is_never_sent_unasked(self):
        self.set(light="lamp", brightness=30)
        self.assertEqual([i for _d, i, _v in self.cloud], ["brightness"])

    def test_names_match_in_any_case_and_spacing_but_never_nearest(self):
        self.lights(ceiling1=light("Ceiling 1"), ceiling2=light("Ceiling 2"))
        for n in ("ceiling1", "Ceiling 1", "CEILING_1"):
            self.assertEqual(g._find(n), "ceiling1")
        self.assertIsNone(g._find("ceiling"))

    def test_mistakes_raise(self):
        for kw in ({"light": "nope", "power": "on"}, {"light": "lamp"}, {"power": "on"},
                   {"light": "lamp", "room": "x", "power": "on"}, {"light": "lamp", "power": "dim"},
                   {"light": "lamp", "color": "red", "kelvin": 3000}, {"light": "lamp", "color": "blurple"}):
            with self.assertRaises(ValueError):
                self.set(**kw)
        self.assertEqual(self.cloud, [])

    def test_a_new_lamp_is_found_without_a_restart(self):
        self.patch(g, "_load_lights", lambda: {"desk": light("Desk")})
        self.set(light="desk", power="on")
        self.assertEqual(self.cloud, [("Desk", "powerSwitch", 1)])


if __name__ == "__main__":
    unittest.main()
