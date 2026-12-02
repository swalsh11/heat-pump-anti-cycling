"""Smoke test the Home Assistant wiring against stubbed homeassistant modules (offline)."""
import asyncio
import importlib
import pathlib
import sys
import types
from datetime import datetime, timedelta, timezone

PKG = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "anti_short_cycle"


def _stub_ha():
    def mod(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        sys.modules[name] = m
        return m

    for n in ("homeassistant", "homeassistant.helpers", "homeassistant.util"):
        mod(n)
    mod("homeassistant.const", STATE_UNAVAILABLE="unavailable", STATE_UNKNOWN="unknown")
    mod("homeassistant.core", Event=object, HomeAssistant=object, callback=lambda f: f)
    mod("homeassistant.helpers.event", async_track_state_change_event=lambda *a, **k: (lambda: None),
        async_track_time_interval=lambda *a, **k: (lambda: None))
    mod("homeassistant.util.dt", utcnow=lambda: datetime.now(timezone.utc))
    sys.modules["homeassistant.util"].dt = sys.modules["homeassistant.util.dt"]
    pkg = types.ModuleType("asc_pkg")
    pkg.__path__ = [str(PKG)]
    sys.modules["asc_pkg"] = pkg
    m = importlib.import_module("asc_pkg.guardian")
    m.dt_util = sys.modules["homeassistant.util.dt"]
    return m


class St:
    def __init__(self, state, attributes):
        self.state, self.attributes = state, attributes


class FakeHass:
    def __init__(self):
        self.s, self.calls, self.tasks = {}, [], []
        self.states = self
        self.services = self

    def get(self, e):
        return self.s.get(e)

    async def async_call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, data))

    def async_create_task(self, coro):
        self.tasks.append(coro)


def _event(old_f, new_f, t, thermostat="OFF"):
    attrs = lambda f: {"INV frequency 1 (rps)": f, "I/U operation mode": "Heating", "Outdoor air temp.": 10.0,
                       "Defrost Operation": "OFF", "Thermostat ON/OFF": thermostat, "Demand Signal": thermostat}
    return types.SimpleNamespace(data={"old_state": St("x", attrs(old_f)), "new_state": St("x", attrs(new_f))})


def test_dry_run_never_writes_and_publishes_status():
    g = _stub_ha()
    hass = FakeHass()
    hass.s["climate.altherma_leaving_water_offset"] = St("heat", {"temperature": 0.0})
    hass.s["sensor.althermasensors"] = St("on", {"INV frequency 1 (rps)": 0, "Thermostat ON/OFF": "ON", "Demand Signal": "ON"})
    gd = g.Guardian(hass, {}, {})
    assert gd.dry_run is True
    gd.start()
    t = datetime.now(timezone.utc)
    f = 0
    for i in range(12):  # 12 on/off pairs, 2 minutes apart, thermostat ON => turndown-type stops
        for nf in (40, 0):
            nxt = t + timedelta(minutes=1)
            g.dt_util.utcnow = lambda x=nxt: x  # noqa
            gd._on_althe(_event(f, nf, nxt, thermostat="ON"))
            f, t = nf, nxt
    for coro in hass.tasks:
        asyncio.run(coro)
    assert hass.calls == []                      # dry run: nothing written
    assert gd.state.isdigit()
    assert gd.attributes["dry_run"] is True


def test_source_only_writes_via_climate_set_temperature():
    src = (PKG / "guardian.py").read_text()
    # the only actuator call is the climate write; the rest are notifications
    assert src.count('"climate", "set_temperature"') == 1
    assert src.count("async_call(") == 3        # climate write, persistent_notification, optional user notify service
    assert '"persistent_notification", "create"' in src
