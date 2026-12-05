"""Live wiring for the Anti Short-Cycle Guardian (Home Assistant integration).

Detection and decision logic is in core.py (ShortCycleDetector and the
setback-coexistence functions), shared with tests/replay.py so the code path
that is backtested is the one that runs here. This module only reads entity
state, feeds the detector, and (when dry_run is off) writes the offset.

Safety: dry_run defaults to ON. In dry run nothing is ever written; the status
sensor and log show what it WOULD do. See REVIEW.md for known gaps.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any, Callable

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (CONF_ALTHERMA, CONF_GAINS_ENTITY, CONF_OFFSET, CONF_RATELIMIT, CONF_UA_ENTITY, ENTITY_DEFAULTS,
                    OPTION_DEFAULTS)
from . import design_curve
from .learn import OutcomeLearner, MODE_LOCKED
from .core import (turndown_margin, EV_INIT, EV_WRITE_FAILED, EXTERNAL_EVENTS, CoexistConfig, OffsetState,
                   ShortCycleDetector, actuation_block, observe_offset, plan_write, ratelimit_ok,
                   record_write)

_LOGGER = logging.getLogger(__name__)

FREQ_ATTR = "INV frequency 1 (rps)"
MODE_ATTR = "I/U operation mode"
OUTDOOR_ATTR = "Outdoor air temp."
DEFROST_ATTR = "Defrost Operation"
LWT_ATTR = "Outlet PHE(R1T)"
LW_SETPOINT_ATTR = "LW setpoint (main)"
ROOM_TEMP_ATTR = "Indoor ambient temp (R1T)"
ROOM_SETPOINT_ATTR = "Room Setpoint"
THERMOSTAT_ATTR = "Thermostat ON/OFF"
DEMAND_ATTR = "Demand Signal"
ONECTA_ROOM_CLIMATE = "climate.altherma_room_temperature"
ONECTA_OUTDOOR_SENSOR = "sensor.altherma_climatecontrol_outdoor_temperature"
MONITOR_INTERVAL = timedelta(seconds=60)


def _f(v: Any) -> float | None:
    try:
        if v in (None, STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


class Guardian:
    def __init__(self, hass: HomeAssistant, data: dict, options: dict) -> None:
        self.hass = hass
        o = {**OPTION_DEFAULTS, **options}
        e = {**ENTITY_DEFAULTS, **data}
        self.althe, self.offset_entity, self.ratelimit_entity = e[CONF_ALTHERMA], e[CONF_OFFSET], e[CONF_RATELIMIT]
        self.ua_entity, self.gains_entity = e[CONF_UA_ENTITY], e[CONF_GAINS_ENTITY]
        self.min_output_kw = float(o["min_output_kw"])
        self.design_json = str(o.get("design_json") or "").strip()
        self.design_status = "none (using min_output_kw)"
        self.ua_prior = float(o["ua_prior_w_per_k"])
        self.gains_default = float(o["gains_default_w"])
        self.dry_run: bool = bool(o["dry_run"])
        self.coexist: bool = bool(o["coexist_with_setback"])
        self.require_ratelimit_signal: bool = bool(o["require_ratelimit_signal"])
        self.ratelimit_floor = int(o["ratelimit_floor"])
        self.monitor_room_gap = bool(o["monitor_room_gap"])
        self.monitor_outdoor = bool(o["monitor_outdoor_temp"])
        self.use_onecta = bool(o["use_onecta_source"])
        self.auto_lock_opt = bool(o.get("auto_lock_learning", False))
        self.room_gap_risk_c = float(o["room_gap_risk_c"])
        self.outdoor_low = float(o["outdoor_risk_low_c"])
        self.outdoor_high = float(o["outdoor_risk_high_c"])
        self.detector = ShortCycleDetector(
            short_run_minutes=float(o["short_run_minutes"]),
            rolling_window_hours=float(o["rolling_window_hours"]),
            short_run_threshold=int(o["short_run_threshold"]),
            step_c=float(o["step_c"]), max_offset_c=float(o["max_offset_c"]),
            min_offset_c=float(o["min_offset_c"]),
            adjustment_cooldown_hours=float(o["adjustment_cooldown_hours"]),
            recovery_quiet_hours=float(o["recovery_quiet_hours"]),
            post_dhw_blackout_minutes=float(o["post_dhw_blackout_minutes"]),
            require_turndown_cause=bool(o["require_turndown_cause"]),
            overshoot_turndown_k=float(o.get("overshoot_turndown_k", OPTION_DEFAULTS["overshoot_turndown_k"])))
        self.coexist_cfg = CoexistConfig()
        self.offset_state = OffsetState()
        self._applied = 0
        self._room_was_risk = False
        self._outdoor_was_risk = False
        self._warn_attrs: dict = {}
        self.note = "Watching for short cycles - no decision yet"
        self.extra: dict = {}
        self.state = "idle"
        self.attributes: dict = {}
        self._cb: Callable[[], None] | None = None
        self._unsubs: list = []
        self.learner = OutcomeLearner(auto_lock=bool(o.get("auto_lock_learning", False)))
        self.notify_service = str(o.get("notify_service") or "").strip()
        self._seen_runs: set = set()
        self._last_save = 0.0
        self._store = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self.coexist:
            self.detector.offset = 0.0
            self._refresh_offset()
        else:
            raw = _f(self._attr(self.offset_entity, "temperature"))
            if raw is not None:
                self.detector.offset = raw
        self._publish()
        self._unsubs.append(async_track_state_change_event(self.hass, [self.althe], self._on_althe))
        self._unsubs.append(async_track_time_interval(self.hass, self._monitor_tick, MONITOR_INTERVAL))
        _LOGGER.info("started: dry_run=%s coexist=%s threshold=%s/%sh", self.dry_run, self.coexist,
                     self.detector.short_run_threshold, self.detector.rolling_window_hours)

    async def async_load(self) -> None:
        from homeassistant.helpers.storage import Store
        if self.design_json:
            try:
                c = design_curve.set_active(design_curve.parse_json(self.design_json))
                self.design_status = f"user: {c.name} (Configure > Design data)"
            except design_curve.DesignDataError as ex:
                design_curve.set_active(None)
                _LOGGER.warning("design data ignored: %s", ex)
        else:
            st = await self.hass.async_add_executor_job(
                design_curve.load_user_file, self.hass.config.path("anti_short_cycle", "ecodesign.json"))
            if st.startswith("user file"):
                self.design_status = st
            elif "ignored" in st:
                _LOGGER.warning("design data: %s", st)
        self._store = Store(self.hass, 1, "anti_short_cycle_learning")
        saved = await self._store.async_load()
        if saved:
            self.learner.load_dict(saved)
            self.learner.auto_lock = bool(self.auto_lock_opt)

    def stop(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs.clear()
        if self._store is not None:
            self.hass.async_create_task(self._store.async_save(self.learner.to_dict()))

    # ------------------------------------------------------------------ learning
    def _effective_offset(self) -> float:
        base = self.offset_state.baseline if self.coexist and self.offset_state.baseline is not None else 0.0
        return round(base + self.detector.offset, 1)

    def _learn_tick(self) -> None:
        now = self._now()
        out = self._warn_attrs.get("outdoor_temp_c")
        if self.detector.current_run_dhw or self.detector._in_post_dhw_blackout(now):
            return
        self.learner.tick(MONITOR_INTERVAL.total_seconds() / 3600.0, out, self._effective_offset())
        self._flush_learning()

    def _learn_runs(self) -> None:
        for r in self.detector.runs:
            if r.end in self._seen_runs:
                continue
            self._seen_runs.add(r.end)
            if r.counted:
                self.learner.short(r.outdoor, self._effective_offset())
        if len(self._seen_runs) > 500:
            self._seen_runs = {r.end for r in self.detector.runs}

    def _flush_learning(self) -> None:
        events = self.learner.pop_events()
        for ev in events:
            self.hass.async_create_task(self._notify_event(ev))
        if self._store is not None and (events or time.monotonic() - self._last_save > 600):
            self._last_save = time.monotonic()
            self.hass.async_create_task(self._store.async_save(self.learner.to_dict()))

    async def _notify_event(self, ev: dict) -> None:
        msgs = {
            "converged": ("Guardian has learned its offsets",
                          "Enough hours at each outdoor band: the best offset per band is stable. Set select.anti_short_cycle_learning_mode to 'locked' to freeze it."),
            "locked": ("Guardian learning locked", "The learned offset table is frozen and now watched for divergence."),
            "diverged": ("Guardian learning has DIVERGED",
                         "Short cycling since the lock is well above what the learned table predicts. The house or the settings changed. Set the learning mode back to 'learn' to re-learn."),
        }
        title, body = msgs.get(ev["kind"], ("Guardian learning event", ev["kind"]))
        body = f"{body} ({ev.get('bands', 0)} bands, {ev.get('hours', 0)} h exposure)"
        try:
            await self.hass.services.async_call("persistent_notification", "create",
                                                {"title": title, "message": body,
                                                 "notification_id": f"asc_learning_{ev['kind']}"})
            svc = self.notify_service
            if svc.startswith("notify.") and "." in svc:
                dom, name = svc.split(".", 1)
                await self.hass.services.async_call(dom, name, {"title": title, "message": body})
        except Exception as ex:  # noqa: BLE001
            _LOGGER.warning("learning notification failed: %s", ex)

    def set_learning_mode(self, mode: str) -> None:
        if mode == MODE_LOCKED:
            self.learner.lock()
        else:
            self.learner.unlock()
        self._flush_learning()
        self._publish()

    def set_update_callback(self, cb: Callable[[], None]) -> None:
        self._cb = cb

    # ------------------------------------------------------------------ helpers
    def _attr(self, entity: str, attr: str) -> Any:
        st = self.hass.states.get(entity)
        return st.attributes.get(attr) if st else None

    def _state(self, entity: str) -> Any:
        st = self.hass.states.get(entity)
        return st.state if st else None

    def _now(self):
        return dt_util.utcnow()

    def _read_thermostat(self) -> bool | None:
        vals = [self._attr(self.althe, a) for a in (THERMOSTAT_ATTR, DEMAND_ATTR)]
        readable = [v for v in vals if isinstance(v, str) and v.strip()]
        if not readable:
            return None
        return any(v.strip().upper() in ("ON", "TRUE", "1") for v in readable)

    def _refresh_offset(self):
        now = self._now()
        raw = _f(self._attr(self.offset_entity, "temperature"))
        obs = observe_offset(self.offset_state, raw, now, self.coexist_cfg)
        self.offset_state = obs.state
        if obs.event in EXTERNAL_EVENTS:
            _LOGGER.info("[SETBACK] %s: %s; nudge reset to 0, baseline now %sC", obs.event, obs.detail,
                         obs.state.baseline)
            self.detector.offset = 0.0
        elif obs.event == EV_WRITE_FAILED:
            _LOGGER.warning("[OFFSET] %s", obs.detail)
            self.detector.offset = obs.state.nudge
        elif obs.event == EV_INIT:
            _LOGGER.info("[OFFSET] %s", obs.detail)
        bo = actuation_block(obs.state, now, self.coexist_cfg)
        self.detector.raise_blocked = bo.raise_blocked
        self.detector.lower_blocked = bo.write_blocked
        return obs

    def _sync_offset_legacy(self) -> None:
        actual = _f(self._attr(self.offset_entity, "temperature"))
        if actual is not None and abs(actual - self.detector.offset) > 0.01:
            _LOGGER.warning("offset changed outside this integration: %sC -> %sC (adopting)",
                            self.detector.offset, actual)
            self.detector.offset = actual

    # ------------------------------------------------------------------ events
    @callback
    def _on_althe(self, event: Event) -> None:
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if new is None:
            return
        nf = new.attributes.get(FREQ_ATTR)
        if old is not None and old.attributes.get(FREQ_ATTR) == nf:
            return
        freq = _f(nf)
        if freq is None:
            return
        now = self._now()
        mode = new.attributes.get(MODE_ATTR)
        outdoor = _f(new.attributes.get(OUTDOOR_ATTR))
        defrost = new.attributes.get(DEFROST_ATTR) == "ON"
        thermostat = self._read_thermostat()
        if self.coexist:
            self._refresh_offset()
        prev_last = self.detector.last_adjustment
        lwt, lws = _f(new.attributes.get(LWT_ATTR)), _f(new.attributes.get(LW_SETPOINT_ATTR))
        overshoot = (lwt - lws) if lwt is not None and lws is not None else None
        self.detector.on_freq_sample(now, freq, mode, outdoor, defrost, thermostat, overshoot)
        self._learn_runs()
        new_decisions = self.detector.decisions[self._applied:]
        self._applied = len(self.detector.decisions)
        self._publish()
        for d in new_decisions:
            self.hass.async_create_task(self._apply_decision(d, prev_last))

    @callback
    def _monitor_tick(self, _now) -> None:
        if self.coexist:
            self._refresh_offset()
        else:
            self._sync_offset_legacy()
        self.detector.note_conditions(self._attr(self.althe, MODE_ATTR),
                                      self._attr(self.althe, DEFROST_ATTR) == "ON", self._read_thermostat())
        self._warn_attrs = self._early_warnings()
        self._learn_tick()
        self._publish()

    def _early_warnings(self) -> dict:
        a: dict = {"onecta_source": self.use_onecta}
        if self.monitor_room_gap:
            if self.use_onecta:
                room = _f(self._attr(ONECTA_ROOM_CLIMATE, "current_temperature"))
                sp = _f(self._attr(ONECTA_ROOM_CLIMATE, "temperature"))
            else:
                room = _f(self._attr(self.althe, ROOM_TEMP_ATTR))
                sp = _f(self._attr(self.althe, ROOM_SETPOINT_ATTR))
            if room is not None and sp is not None:
                gap = round(room - sp, 2)
                risk = gap >= self.room_gap_risk_c
                a["room_gap_c"], a["room_gap_risk"] = gap, risk
                if risk and not self._room_was_risk:
                    _LOGGER.info("[MONITOR] room gap in risk zone: room=%s setpoint=%s gap=%s", room, sp, gap)
                self._room_was_risk = risk
        if self.monitor_outdoor:
            out = (_f(self._state(ONECTA_OUTDOOR_SENSOR)) if self.use_onecta
                   else _f(self._attr(self.althe, OUTDOOR_ATTR)))
            if out is not None:
                risk = self.outdoor_low <= out <= self.outdoor_high
                a["outdoor_temp_c"], a["outdoor_temp_risk"] = out, risk
                if risk and not self._outdoor_was_risk:
                    _LOGGER.info("[MONITOR] outdoor temp in risk band: %sC", out)
                self._outdoor_was_risk = risk
        # Turndown margin: can the compressor match the demand, or must it cycle? (observation only)
        try:
            if self.use_onecta:
                room = _f(self._attr(ONECTA_ROOM_CLIMATE, "current_temperature"))
                out = _f(self._state(ONECTA_OUTDOOR_SENSOR))
            else:
                room = _f(self._attr(self.althe, ROOM_TEMP_ATTR))
                out = _f(self._attr(self.althe, OUTDOOR_ATTR))
            ua = _f(self._state(self.ua_entity))
            ua_src = "heat-loss estimator" if ua is not None and 50 <= ua <= 600 else "prior"
            if ua_src == "prior":
                ua = self.ua_prior
            gains = _f(self._state(self.gains_entity))
            gains_src = "gains sensor" if gains is not None else "default"
            if gains is None:
                gains = self.gains_default
            if room is not None and out is not None:
                # with user/ecodesign data the turndown floor follows the unit's declared part-load output
                has_design = self.design_status.startswith("user")
                floor_kw = design_curve.min_output_kw(out) if has_design else self.min_output_kw
                tm = turndown_margin(ua, room, out, gains, floor_kw)
                a.update({"min_output_used_kw": round(floor_kw, 2),
                          "min_output_source": "design data" if has_design else "min_output_kw option",
                          "design_data": self.design_status})
                a.update({"turndown_margin_kw": tm["margin_kw"], "expected_demand_kw": tm["demand_kw"],
                          "expected_min_duty": tm["duty"], "turndown_outdoor_c": tm["turndown_outdoor_c"],
                          "heat_loss_used_w_per_k": round(ua, 1), "heat_loss_source": ua_src,
                          "useful_gains_used_w": round(gains), "useful_gains_source": gains_src})
        except Exception as ex:  # noqa: BLE001 - observation only; never break the guardian
            _LOGGER.debug("turndown margin unavailable: %s", ex)
        return a

    # ------------------------------------------------------------------ actuation
    async def _apply_decision(self, decision, prev_last) -> None:
        target = decision.to_offset
        plan = None
        if self.coexist:
            self._refresh_offset()
            plan = plan_write(self.offset_state, decision.to_offset, decision.kind, self._now(), self.coexist_cfg)
            if plan.action != "write":
                self.detector.offset = decision.from_offset
                self.detector.last_adjustment = prev_last
                self.note = f"held: {plan.reason}"
                _LOGGER.info("HOLD %s (nudge %s->%s): %s", decision.kind, decision.from_offset,
                             decision.to_offset, plan.reason)
                self._publish(short_count=decision.short_count)
                return
            self.detector.offset = plan.nudge
            target = plan.target_total
        if self.dry_run:
            self.note = decision.reason
            self.extra = {"would_adjust_to": decision.to_offset}
            _LOGGER.info("[DRY RUN] would set %s to %sC - %s", self.offset_entity, target, decision.reason)
            self._publish(short_count=decision.short_count)
            return
        remaining = _f(self._state(self.ratelimit_entity))
        if not ratelimit_ok(remaining, self.ratelimit_floor, self.require_ratelimit_signal):
            _LOGGER.warning("SKIPPING adjustment to %sC: rate-limit budget low or unreadable (%r)", target, remaining)
            if self.coexist:
                self.detector.offset = decision.from_offset
                self.detector.last_adjustment = prev_last
            return
        await self.hass.services.async_call(
            "climate", "set_temperature", {"entity_id": self.offset_entity, "temperature": target}, blocking=True)
        if self.coexist and plan is not None:
            self.offset_state = record_write(self.offset_state, plan, self._now())
        self.note = decision.reason
        self.extra = {"adjusted_to": decision.to_offset}
        _LOGGER.info("Set %s to %sC (nudge %s -> %s) - %s", self.offset_entity, target, decision.from_offset,
                     decision.to_offset, decision.reason)
        self._publish(short_count=decision.short_count)

    # ------------------------------------------------------------------ status
    def _publish(self, short_count: int | None = None) -> None:
        d = self.detector
        sc = short_count if short_count is not None else d.short_count()
        self.state = str(sc)
        base = self.offset_state.baseline
        backoff = "n/a"
        if self.coexist:
            backoff = actuation_block(self.offset_state, self._now(), self.coexist_cfg).raise_blocked or "none"
        self.attributes = {
            "dry_run": self.dry_run, "rolling_window_hours": d.rolling_window_hours,
            "short_run_threshold": d.short_run_threshold, "runs_in_window": len(d.runs),
            "short_runs_actionable": d.short_count(), "short_runs_all": d.short_count_raw(),
            "stop_causes": ", ".join(f"{k}={v}" for k, v in d.cause_counts().items()),
            "post_dhw_blackout_minutes": d.post_dhw_blackout_minutes,
            "require_turndown_cause": d.require_turndown_cause,
            "current_offset": round(d.offset, 1), "coexist_with_setback": self.coexist,
            "baseline_offset": round(base, 1) if base is not None else None, "backoff": backoff,
            "last_adjustment": d.last_adjustment.isoformat() if d.last_adjustment else "none yet",
            "learning_mode": self.learner.mode, "learning_status": self.learner.status,
            "learning": self.learner.summary(self._warn_attrs.get("outdoor_temp_c")),
            "note": self.note, **self._warn_attrs, **self.extra}
        if self._cb:
            self._cb()
