"""AppDaemon app: detect heat-pump short-cycling live and nudge the weather
compensation curve (leaving-water-offset) to stop it, within safe bounds.

Background / mechanism (see heat-pump-design / heat-pump-monitoring skills):
short-cycling is almost always heat demand falling below the compressor's
minimum modulated output, not a fault. Once at minimum turndown, the
compressor still outputs more than the room needs at mild outdoor temps or a
tight setback, so it switches off rather than modulating further down, then
back on shortly after -> short run. Raising the leaving-water-offset (flow
temp) at a given outdoor temp increases the *required* compressor lift for
the same heat delivered, pushing it further from its minimum-Hz floor and
smoothing modulation -- at a modest efficiency cost. This app only ever nudges
that offset (never the room setpoint, which doesn't address the mechanism),
in small bounded steps, rate-limited, and reverts the offset back down again
once cycling settles so the efficiency cost doesn't become permanent.

Detection/decision logic itself lives in core.py (ShortCycleDetector), shared
with tests/replay.py so the same code path is what gets backtested against
real recorder history - this file is just the live HA/AppDaemon wiring.

Detector input: sensor.althermasensors attribute "INV frequency 1 (rps)" > 0
is read as compressor-on (local, ESPAltherma via MQTT, no API rate limit).
DHW cycles are excluded via the "I/U operation mode" attribute.

Actuator: climate.altherma_leaving_water_offset (Onecta cloud gateway,
rate-limited to ~200 calls/day -- see sensor.altherma_gateway_ratelimit_remaining_day).
Writes are infrequent by design (cooldown-gated), so this is never a
bottleneck in practice, but the app still checks the remaining-call budget
before writing and skips (logging why) if it's low.

Safety defaults: starts in dry_run (logs + exposes what it WOULD do, never
calls the service) until explicitly turned off in apps.yaml.

Early-warning monitoring (added 2026-11-29, OBSERVATION ONLY for now): logs
two candidate leading indicators, each independently toggleable via its own
input_boolean, so a week of real data can be gathered before deciding whether
either should actually gate a decision. Neither affects dry_run/live
behaviour or the actuator in any way yet - pure logging/sensor-attribute
exposure:

- **Room gap** (`room_temp - room_setpoint`): per live analysis of this
  house's own data, short-run share rises from ~50% at/below setpoint to
  ~75-85% once the room is 2C+ above it - a room already above target has
  negligible real demand, which is the actual precursor to a short cycle.
  Read from sensor.althermasensors ("Indoor ambient temp (R1T)" / "Room
  Setpoint") - local, no rate limit, same entity already polled for
  frequency/mode/outdoor.
- **Outdoor temp band**: short-run share measured at 70-81% in the 8-16C
  outdoor range vs ~30-40% below 5C - the classic ΔT-starvation mild-weather
  signature. Already sampled every tick; this just adds an explicit
  risk-band flag alongside the raw value.

Both signals sample on their own 60s heartbeat (independent of the
ESPAltherma-driven detector), and each can independently read from either
ESPAltherma (local, default) or the Daikin Onecta cloud gateway, toggled by
`input_boolean.asc_use_onecta_source`. This is the one part of the whole app
that *can* run without ESPAltherma at all (see the benchmark section/README
for why the core short-cycle detector itself still can't) - useful for
someone who only has the Onecta integration and wants the room-gap/outdoor
leading indicators without ESPAltherma hardware. Reading HA's cached entity
state this way doesn't consume Onecta's daily call budget - only writes
(the actuator) and the integration's own background polling do.
"""

from __future__ import annotations

import threading
import time

import appdaemon.plugins.hass.hassapi as hass

from core import (EV_INIT, EV_WRITE_FAILED, EXTERNAL_EVENTS, CoexistConfig, OffsetState, ShortCycleDetector,
                  actuation_block, observe_offset, plan_write, ratelimit_ok,
                  record_write)

ALTHERMA_SENSOR = "sensor.althermasensors"
OFFSET_ENTITY = "climate.altherma_leaving_water_offset"
RATELIMIT_SENSOR = "sensor.altherma_gateway_ratelimit_remaining_day"

FREQ_ATTR = "INV frequency 1 (rps)"
MODE_ATTR = "I/U operation mode"
OUTDOOR_ATTR = "Outdoor air temp."
DEFROST_ATTR = "Defrost Operation"
ROOM_TEMP_ATTR = "Indoor ambient temp (R1T)"
ROOM_SETPOINT_ATTR = "Room Setpoint"
# Start/stop authority. On the reference system control_mode = roomTemperature,
# so the room controller (Madoka) decides *whether* the unit runs and the
# weather-dependent curve only decides *how hot* the water is. A stop with the
# thermostat already open is the room reaching target, which raising the curve
# makes worse, not better - so the cause has to be read, not assumed.
# See REVIEW.md finding 1.
THERMOSTAT_ATTR = "Thermostat ON/OFF"
DEMAND_ATTR = "Demand Signal"

ROOM_GAP_MONITOR_ENTITY = "input_boolean.asc_monitor_room_gap"
OUTDOOR_MONITOR_ENTITY = "input_boolean.asc_monitor_outdoor_temp"
ONECTA_SOURCE_ENTITY = "input_boolean.asc_use_onecta_source"

# Live-adjustable setpoints: each maps a config/instance-attribute name to an
# optional input_number entity. If the entity exists, its current value wins
# every tick (no restart needed to change it); if it doesn't exist, the
# apps.yaml value (or hardcoded default below) is used instead. See the
# "Advanced Configuration" Lovelace card for sliders on all of these.
LIVE_CONFIG_ENTITIES = {
    "short_run_minutes": "input_number.asc_short_run_minutes",
    "rolling_window_hours": "input_number.asc_rolling_window_hours",
    "short_run_threshold": "input_number.asc_short_run_threshold",
    "step_c": "input_number.asc_step_c",
    "max_offset_c": "input_number.asc_max_offset_c",
    "min_offset_c": "input_number.asc_min_offset_c",
    "adjustment_cooldown_hours": "input_number.asc_adjustment_cooldown_hours",
    "recovery_quiet_hours": "input_number.asc_recovery_quiet_hours",
    "ratelimit_floor": "input_number.asc_ratelimit_floor",
    "room_gap_risk_c": "input_number.asc_room_gap_risk_c",
    "outdoor_risk_low_c": "input_number.asc_outdoor_risk_low_c",
    "outdoor_risk_high_c": "input_number.asc_outdoor_risk_high_c",
}
INT_FIELDS = {"short_run_threshold", "ratelimit_floor"}

ROOM_GAP_RISK_C_DEFAULT = 1.5       # room this far or more above setpoint = elevated risk, per measured data
OUTDOOR_RISK_LOW_C_DEFAULT = 8.0    # 8-16C band measured at 70-81% short-run share
OUTDOOR_RISK_HIGH_C_DEFAULT = 16.0

# Onecta-sourced equivalents, used instead of the ESPAltherma attributes
# above when ONECTA_SOURCE_ENTITY is "on" - no ESPAltherma hardware required
# for this part. See module docstring.
ONECTA_ROOM_CLIMATE = "climate.altherma_room_temperature"   # current_temperature + temperature (setpoint) attrs
ONECTA_OUTDOOR_SENSOR = "sensor.altherma_climatecontrol_outdoor_temperature"  # state itself is the value

MONITOR_INTERVAL_S = 60
# Our own offset writes take ~20s to land on the unit (measured); ignore
# entity reads for this long afterwards so we don't 'correct' our own write.
OFFSET_SETTLE_SECONDS = 120

STATUS_SENSOR = "sensor.anti_short_cycle_guardian"


class AntiShortCycle(hass.Hass):
    def initialize(self):
        cfg = self.args

        self.dry_run: bool = bool(cfg.get("dry_run", True))
        self.ratelimit_floor: int = int(cfg.get("ratelimit_floor", 20))
        self.pause_entity: str | None = cfg.get("pause_entity")

        self.detector = ShortCycleDetector(
            short_run_minutes=float(cfg.get("short_run_minutes", 5)),
            rolling_window_hours=float(cfg.get("rolling_window_hours", 3)),
            short_run_threshold=int(cfg.get("short_run_threshold", 4)),
            step_c=float(cfg.get("step_c", 1.0)),
            max_offset_c=float(cfg.get("max_offset_c", 5.0)),
            min_offset_c=float(cfg.get("min_offset_c", 0.0)),
            adjustment_cooldown_hours=float(cfg.get("adjustment_cooldown_hours", 24)),
            recovery_quiet_hours=float(cfg.get("recovery_quiet_hours", 48)),
            post_dhw_blackout_minutes=float(cfg.get("post_dhw_blackout_minutes", 20)),
            require_turndown_cause=bool(cfg.get("require_turndown_cause", True)),
        )
        starting_offset = self._safe_float(
            self.get_state(OFFSET_ENTITY, attribute="temperature")
        )
        if starting_offset is not None:
            self.detector.offset = starting_offset

        # Setback coexistence (REVIEW.md finding 2c). When on, detector.offset
        # is a NUDGE on top of the externally-owned baseline, and every write
        # goes through core.plan_write. When off, the legacy absolute-offset
        # behaviour is kept unchanged.
        self.coexist: bool = bool(cfg.get("coexist_with_setback", True))
        self.require_ratelimit_signal: bool = bool(cfg.get("require_ratelimit_signal", True))
        self.coexist_cfg = CoexistConfig(**{
            k: (float(cfg[k]) if k != "backoff_during_setback" else bool(cfg[k]))
            for k in (
                "setback_min_step_c", "offset_tolerance_c", "settle_seconds",
                "backoff_after_setback_end_hours",
                "backoff_after_setback_start_minutes", "backoff_during_setback",
                "transition_guard_minutes", "offset_max_age_minutes",
                "setback_below_c", "abs_min_offset_c", "abs_max_offset_c",
            ) if cfg.get(k) is not None
        })
        self.offset_state = OffsetState()
        self._offset_lock = threading.RLock()
        if self.coexist:
            # Nudge starts at 0: whatever the entity holds is the baseline.
            self.detector.offset = 0.0
            self._refresh_offset()

        self.room_gap_risk_c = float(cfg.get("room_gap_risk_c", ROOM_GAP_RISK_C_DEFAULT))
        self.outdoor_risk_low_c = float(cfg.get("outdoor_risk_low_c", OUTDOOR_RISK_LOW_C_DEFAULT))
        self.outdoor_risk_high_c = float(cfg.get("outdoor_risk_high_c", OUTDOOR_RISK_HIGH_C_DEFAULT))

        self._applied_decisions = 0
        self._room_gap_was_risk = False
        self._outdoor_was_risk = False
        self._last_warning_attrs: dict = {}
        self._last_write_ts: float | None = None
        self._status_lock = threading.Lock()
        self._publish_status(note="Watching for short cycles - no decision yet")

        self.listen_state(self._freq_changed, ALTHERMA_SENSOR, attribute=FREQ_ATTR)
        self.run_every(self._monitor_tick, "now", MONITOR_INTERVAL_S)

        self.log(
            f"anti_short_cycle initialised: dry_run={self.dry_run} "
            f"threshold={self.detector.short_run_threshold} short runs / "
            f"{self.detector.rolling_window_hours}h window, "
            f"step={self.detector.step_c}C, "
            f"bounds=[{self.detector.min_offset_c},{self.detector.max_offset_c}]C, "
            f"starting offset={self.detector.offset}C "
            f"coexist_with_setback={self.coexist}"
            + (f" baseline={self.offset_state.baseline}" if self.coexist else "")
        )

    def _sync_config_from_ha(self):
        """Pull any live overrides from the input_number helpers in
        LIVE_CONFIG_ENTITIES, so a setpoint can be changed from the
        "Advanced Configuration" Lovelace card without an AppDaemon restart.
        Falls back silently to the existing value (apps.yaml default, or
        whatever was last set) if a helper doesn't exist or isn't numeric."""
        for field, entity_id in LIVE_CONFIG_ENTITIES.items():
            value = self._safe_float(self.get_state(entity_id))
            if value is None:
                continue
            if field in INT_FIELDS:
                value = int(value)
            if field in ("room_gap_risk_c", "outdoor_risk_low_c", "outdoor_risk_high_c"):
                setattr(self, field, value)
            elif field == "ratelimit_floor":
                self.ratelimit_floor = value
            else:
                setattr(self.detector, field, value)

    def _freq_changed(self, entity, attribute, old, new, kwargs):
        self._sync_config_from_ha()
        try:
            freq = float(new)
        except (TypeError, ValueError):
            return

        now = self.get_now()
        mode = self.get_state(ALTHERMA_SENSOR, attribute=MODE_ATTR)
        outdoor = self._safe_float(self.get_state(ALTHERMA_SENSOR, attribute=OUTDOOR_ATTR))
        defrost = self.get_state(ALTHERMA_SENSOR, attribute=DEFROST_ATTR) == "ON"
        thermostat = self._read_thermostat()
        if self.coexist:
            self._refresh_offset()   # also sets detector.raise_blocked/lower_blocked
        prev_last_adjustment = self.detector.last_adjustment

        if self.pause_entity and self.get_state(self.pause_entity) != "on":
            # Still track runs while paused so the window is warm if re-enabled,
            # just don't act on new decisions.
            self.detector.on_freq_sample(now, freq, mode, outdoor, defrost, thermostat)
            self._publish_status(short_count=self.detector.short_count(), **self._last_warning_attrs)
            return

        self.detector.on_freq_sample(now, freq, mode, outdoor, defrost, thermostat)
        self._publish_status(short_count=self.detector.short_count(), **self._last_warning_attrs)

        new_decisions = self.detector.decisions[self._applied_decisions:]
        for decision in new_decisions:
            self._apply_decision(decision, prev_last_adjustment)
        self._applied_decisions = len(self.detector.decisions)

    def _monitor_tick(self, kwargs):
        """Independent 60s heartbeat for the early-warning signals - decoupled
        from the ESPAltherma-driven detector above so the room-gap/outdoor
        monitoring keeps working (Onecta-only mode) even without ESPAltherma.
        Observation-only - see module docstring.

        Also serves as the guaranteed 60s-resolution check on DHW/defrost
        during an in-progress run: _freq_changed only fires when the frequency
        itself changes, so a mid-run mode switch could otherwise go unseen."""
        self._sync_config_from_ha()
        if self.coexist:
            self._refresh_offset()
        else:
            self._sync_offset_from_ha()
        self.detector.note_conditions(
            self.get_state(ALTHERMA_SENSOR, attribute=MODE_ATTR),
            self.get_state(ALTHERMA_SENSOR, attribute=DEFROST_ATTR) == "ON",
            self._read_thermostat(),
        )
        self._last_warning_attrs = self._sample_early_warnings()
        self._publish_status(
            short_count=self.detector.short_count(), **self._last_warning_attrs
        )

    def _read_thermostat(self) -> bool | None:
        """Is the room controller currently calling for heat?

        Returns True (calling), False (satisfied), or None if neither signal is
        readable - in which case the detector declines to classify, and with
        `require_turndown_cause` on it will not count the stop. Failing closed
        is deliberate: acting on an unclassified stop is exactly the runaway
        described in REVIEW.md finding 1.

        Either signal being ON is read as calling for heat. They normally agree;
        `Demand Signal` is the one the outdoor unit actually acts on, while
        `Thermostat ON/OFF` is the room controller's own contact, so taking the
        OR means a momentary disagreement during a transition cannot be
        misread as 'satisfied'."""
        values = [
            self.get_state(ALTHERMA_SENSOR, attribute=attr)
            for attr in (THERMOSTAT_ATTR, DEMAND_ATTR)
        ]
        readable = [v for v in values if isinstance(v, str) and v.strip()]
        if not readable:
            return None
        return any(v.strip().upper() in ("ON", "TRUE", "1") for v in readable)

    def _refresh_offset(self):
        """Coexistence mode: read the entity, fold it into offset_state, react
        to external writes, and refresh the detector's block flags. An
        unreadable entity leaves the state untouched; actuation_block then
        fails closed once the last good read goes stale."""
        with self._offset_lock:
            now = self.get_now()
            raw = self._safe_float(self.get_state(OFFSET_ENTITY, attribute="temperature"))
            obs = observe_offset(self.offset_state, raw, now, self.coexist_cfg)
            self.offset_state = obs.state
            if obs.event in EXTERNAL_EVENTS:
                # The external writer erased our nudge (it writes absolutes),
                # so the detector's idea of it must go too - dry run included.
                self.log(
                    f"[SETBACK] {obs.event}: {obs.detail}; nudge reset to 0, "
                    f"baseline now {obs.state.baseline}C",
                    level="INFO",
                )
                self.detector.offset = 0.0
            elif obs.event == EV_WRITE_FAILED:
                self.log(f"[OFFSET] {obs.detail}", level="WARNING")
                self.detector.offset = obs.state.nudge
            elif obs.event == EV_INIT:
                self.log(f"[OFFSET] {obs.detail}")
            bo = actuation_block(obs.state, now, self.coexist_cfg)
            self.detector.raise_blocked = bo.raise_blocked
            self.detector.lower_blocked = bo.write_blocked
            return obs

    def _sync_offset_from_ha(self):
        """Keep the detector's idea of the current offset tied to reality.

        The offset used to be read once at initialize() and then tracked purely
        internally, so anything else that moved it - the Onecta schedule, the
        Daikin app, a human, a manual test - silently desynchronised the app's
        model, after which it would compute `stale_offset + step` and write a
        value that meant nothing.

        Our own writes take ~20s to land on the unit, so reads are ignored for
        a settling window afterwards; otherwise we would see the pre-write value
        and immediately 'correct' it back."""
        if (self._last_write_ts is not None
                and time.time() - self._last_write_ts < OFFSET_SETTLE_SECONDS):
            return
        actual = self._safe_float(self.get_state(OFFSET_ENTITY, attribute="temperature"))
        if actual is None:
            return
        if abs(actual - self.detector.offset) > 0.01:
            self.log(
                f"offset changed outside this app: {self.detector.offset}C -> "
                f"{actual}C (adopting the real value)",
                level="WARNING",
            )
            self.detector.offset = actual

    def _sample_early_warnings(self) -> dict:
        """Observation-only: logs two candidate leading indicators, each
        independently toggleable. Does not feed any decision yet - see the
        module docstring. Returns attrs to merge into the status sensor."""
        attrs = {}
        use_onecta = self.get_state(ONECTA_SOURCE_ENTITY) == "on"
        attrs["onecta_source"] = use_onecta

        if self.get_state(ROOM_GAP_MONITOR_ENTITY) == "on":
            if use_onecta:
                room_temp = self._safe_float(
                    self.get_state(ONECTA_ROOM_CLIMATE, attribute="current_temperature")
                )
                setpoint = self._safe_float(
                    self.get_state(ONECTA_ROOM_CLIMATE, attribute="temperature")
                )
            else:
                room_temp = self._safe_float(
                    self.get_state(ALTHERMA_SENSOR, attribute=ROOM_TEMP_ATTR)
                )
                setpoint = self._safe_float(
                    self.get_state(ALTHERMA_SENSOR, attribute=ROOM_SETPOINT_ATTR)
                )
            if room_temp is not None and setpoint is not None:
                gap = round(room_temp - setpoint, 2)
                is_risk = gap >= self.room_gap_risk_c
                attrs["room_gap_c"] = gap
                attrs["room_gap_risk"] = is_risk
                if is_risk and not self._room_gap_was_risk:
                    self.log(
                        f"[MONITOR] room gap entered risk zone "
                        f"({'onecta' if use_onecta else 'espaltherma'}): "
                        f"room={room_temp}C setpoint={setpoint}C gap={gap}C "
                        f"(>= {self.room_gap_risk_c}C)"
                    )
                self._room_gap_was_risk = is_risk
        else:
            attrs["room_gap_risk"] = None

        if self.get_state(OUTDOOR_MONITOR_ENTITY) == "on":
            if use_onecta:
                outdoor = self._safe_float(self.get_state(ONECTA_OUTDOOR_SENSOR))
            else:
                outdoor = self._safe_float(
                    self.get_state(ALTHERMA_SENSOR, attribute=OUTDOOR_ATTR)
                )
            if outdoor is not None:
                is_risk = self.outdoor_risk_low_c <= outdoor <= self.outdoor_risk_high_c
                attrs["outdoor_temp_c"] = outdoor
                attrs["outdoor_temp_risk"] = is_risk
                if is_risk and not self._outdoor_was_risk:
                    self.log(
                        f"[MONITOR] outdoor temp entered risk band "
                        f"({'onecta' if use_onecta else 'espaltherma'}): "
                        f"{outdoor}C (within [{self.outdoor_risk_low_c},{self.outdoor_risk_high_c}]C)"
                    )
                self._outdoor_was_risk = is_risk
        else:
            attrs["outdoor_temp_risk"] = None

        return attrs

    def _apply_decision(self, decision, prev_last_adjustment=None):
        target_abs = decision.to_offset
        if self.coexist:
            # Re-read immediately before acting: a setback transition may have
            # landed since the detector evaluated. Plan from the fresh baseline.
            with self._offset_lock:
                self._refresh_offset()
                plan = plan_write(self.offset_state, decision.to_offset,
                                  decision.kind, self.get_now(), self.coexist_cfg)
                if plan.action != "write":
                    # Undo the detector's optimistic bookkeeping so the cooldown
                    # is not spent on something that never happened.
                    self.detector.offset = decision.from_offset
                    self.detector.last_adjustment = prev_last_adjustment
                    self.log(f"HOLD {decision.kind} (nudge {decision.from_offset}"
                             f"->{decision.to_offset}): {plan.reason}")
                    self._publish_status(short_count=decision.short_count,
                                         note=f"held: {plan.reason}")
                    return
                self.detector.offset = plan.nudge
                target_abs = plan.target_total
        if self.dry_run:
            self.log(
                f"[DRY RUN] would set {OFFSET_ENTITY} "
                + (f"to {target_abs}C (baseline {self.offset_state.baseline}C + nudge "
                   f"{decision.to_offset}C)" if self.coexist else
                   f"offset {decision.from_offset}C -> {decision.to_offset}C")
                + f" - {decision.reason}"
            )
            self._publish_status(
                short_count=decision.short_count,
                would_adjust_to=decision.to_offset,
                note=decision.reason,
            )
            return

        remaining = self._safe_float(self.get_state(RATELIMIT_SENSOR))
        if not ratelimit_ok(remaining, self.ratelimit_floor, self.require_ratelimit_signal):
            self.log(
                f"SKIPPING adjustment to {target_abs}C: Onecta rate-limit budget "
                f"low or unreadable ({remaining!r} remaining) - {decision.reason}",
                level="WARNING",
            )
            if self.coexist:
                self.detector.offset = decision.from_offset
                self.detector.last_adjustment = prev_last_adjustment
            return

        self.call_service(
            "climate/set_temperature",
            entity_id=OFFSET_ENTITY,
            temperature=target_abs,
        )
        self._last_write_ts = time.time()
        if self.coexist:
            with self._offset_lock:
                self.offset_state = record_write(self.offset_state, plan, self.get_now())
        self.log(
            f"Set {OFFSET_ENTITY} to {target_abs}C "
            f"(nudge {decision.from_offset}C -> {decision.to_offset}C) - {decision.reason}"
        )
        self._publish_status(
            short_count=decision.short_count,
            adjusted_to=decision.to_offset,
            note=decision.reason,
        )

    def _publish_status(self, **attrs):
        short_count = attrs.pop("short_count", None)
        state = str(short_count) if short_count is not None else "idle"

        # AppDaemon's set_state() silently drops any attribute whose value
        # is Python-falsy (False, 0.0, None) before sending to HA - confirmed
        # by comparing against a direct REST call, which preserves them
        # fine. Work around it by never handing it a bare falsy value for
        # anything we actually want displayed.
        payload = {
            "friendly_name": "Anti Short-Cycle Guardian",
            "dry_run": "true" if self.dry_run else "false",
            "rolling_window_hours": self.detector.rolling_window_hours,
            "short_run_threshold": self.detector.short_run_threshold,
            "runs_in_window": len(self.detector.runs) or "0",
            # short_runs_actionable is what the threshold is compared against;
            # short_runs_all is every short run whatever stopped it. The gap
            # between them is how much apparent cycling is thermostat-driven
            # and therefore not something this app can fix.
            "short_runs_actionable": str(self.detector.short_count()),
            "short_runs_all": str(self.detector.short_count_raw()),
            "stop_causes": ", ".join(
                f"{k}={v}" for k, v in self.detector.cause_counts().items()
            ),
            "post_dhw_blackout_minutes": self.detector.post_dhw_blackout_minutes,
            "require_turndown_cause": "true" if self.detector.require_turndown_cause else "false",
            "current_offset": f"{self.detector.offset:.1f}",
            "coexist_with_setback": "true" if self.coexist else "false",
            "baseline_offset": (
                f"{self.offset_state.baseline:.1f}"
                if self.offset_state.baseline is not None else "unknown"
            ),
            "backoff": (
                (actuation_block(self.offset_state, self.get_now(), self.coexist_cfg)
                 .raise_blocked or "none") if self.coexist else "n/a"
            ),
            "last_adjustment": self.detector.last_adjustment.isoformat()
            if self.detector.last_adjustment
            else "none yet",
            **attrs,
        }
        # Same reasoning for anything the caller passes in: a bare False/0/None
        # here would otherwise vanish the same way.
        for key in ("room_gap_risk", "outdoor_temp_risk"):
            if key in payload and not payload[key]:
                payload[key] = "false" if payload[key] is False else "n/a (monitor off)"
        if payload.get("room_gap_c") == 0:
            payload["room_gap_c"] = "0.0"
        if payload.get("outdoor_temp_c") == 0:
            payload["outdoor_temp_c"] = "0.0"
        # Concurrent calls from _freq_changed (ESPAltherma-driven) and
        # _monitor_tick (independent 60s heartbeat) both write this same
        # entity - serialise so they can't race/corrupt each other.
        with self._status_lock:
            try:
                self.set_state(STATUS_SENSOR, state=state, attributes=payload)
            except Exception as exc:
                self.log(f"_publish_status failed: {exc!r} payload={payload}", level="ERROR")

    @staticmethod
    def _safe_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
