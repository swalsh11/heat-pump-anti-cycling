"""Pure-Python short-cycle detection + curve-offset decision logic, no
Home Assistant / AppDaemon dependency, so it can be driven live by
anti_short_cycle.py or replayed offline against recorder history by
tests/replay.py against the same code path.

See anti_short_cycle.py's module docstring for the mechanism this encodes.
"""

from __future__ import annotations

from collections import deque
import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

DHW_MODE_VALUE = "DHW"

# Stop causes. Only TURNDOWN is the case this app's intervention addresses;
# raising the curve on a THERMOSTAT stop makes the metric worse, not better
# (see REVIEW.md finding 1).
CAUSE_TURNDOWN = "turndown"
CAUSE_THERMOSTAT = "thermostat"
CAUSE_UNKNOWN = "unknown"


@dataclass
class Run:
    end: datetime
    duration_min: float
    is_short: bool
    outdoor: float | None
    cause: str = CAUSE_UNKNOWN
    counted: bool = False     # did this run contribute to the short count?


@dataclass
class Decision:
    time: datetime
    kind: str          # "raise" | "lower"
    from_offset: float
    to_offset: float
    short_count: int
    reason: str


@dataclass
class ShortCycleDetector:
    short_run_minutes: float = 5
    rolling_window_hours: float = 3
    short_run_threshold: int = 4
    step_c: float = 1.0
    max_offset_c: float = 5.0
    min_offset_c: float = 0.0
    adjustment_cooldown_hours: float = 24
    recovery_quiet_hours: float = 48

    # A run that starts within this many minutes of a DHW run ending is not a
    # clean space-heating sample: the circuit is still full of tank-temperature
    # water, so the unit starts, overshoots its leaving-water setpoint and stops
    # again within a few minutes. Measured on the reference house 2026-11-30:
    # the only two genuine short runs of the day were at 06:33 and 06:41,
    # 4 and 12 minutes after a DHW run ended at 06:29, and by 06:49 the same
    # conditions produced a clean 65-minute modulating run. Those runs carry
    # mode == "Heating" and defrost == off throughout, so the mid-run exclusion
    # does not catch them - only elapsed time since DHW does.
    post_dhw_blackout_minutes: float = 20

    # Only count stops the app can actually fix. With this on (the default),
    # a run that ended because the room thermostat opened - or whose cause
    # could not be established, because the thermostat signal was unavailable -
    # does not contribute to the short count. See REVIEW.md finding 1: in a
    # thermostat-driven regime raising flow temp *shortens* the on-period, so
    # counting those stops creates a runaway.
    require_turndown_cause: bool = True

    # Overshoot evidence. The unit stops itself when the leaving water runs
    # this far above the weather-curve setpoint (minimum output > demand).
    # Measured 2026-12-01: 10 short runs of 2-4 min, each ending with flow
    # 1-1.5 K over setpoint while the room moved ~0.1 K - far too little for
    # the room thermostat to have been the cause, yet the thermostat latch
    # read it as the cause. When the water overshot by at least this much the
    # stop is classed turndown whatever the thermostat reading. 0 disables.
    overshoot_turndown_k: float = 0.8

    runs: deque = field(default_factory=deque)
    compressor_on_since: datetime | None = field(default=None, init=False)
    current_run_mode: str | None = field(default=None, init=False)
    current_run_excluded: bool = field(default=False, init=False)
    current_run_dhw: bool = field(default=False, init=False)
    last_dhw_end: datetime | None = field(default=None, init=False)
    last_thermostat: bool | None = field(default=None, init=False)
    recent_overshoot: deque = field(default_factory=lambda: deque(maxlen=2), init=False)
    last_adjustment: datetime | None = field(default=None, init=False)
    # In setback-coexistence mode `offset` is the app's NUDGE (a delta on top
    # of whatever the external schedule has set), not an absolute entity value.
    offset: float = 0.0

    # Set by the caller before each sample (see actuation_block). A non-empty
    # string means "do not act now, and here is why". A suppressed decision
    # does NOT consume the cooldown or move `offset`.
    raise_blocked: str | None = None
    lower_blocked: str | None = None
    suppressed: list = field(default_factory=list)

    decisions: list = field(default_factory=list)

    @staticmethod
    def _is_excluded(mode: str | None, defrost: bool) -> bool:
        return mode == DHW_MODE_VALUE or bool(defrost)

    def note_conditions(self, mode: str | None, defrost: bool = False,
                        thermostat: bool | None = None):
        """Mark the in-progress run as not-clean-space-heating if it touches DHW
        or a defrost at ANY point, not just at its first sample.

        A run interrupted mid-way by a DHW call (3-way valve diverts) or by a
        defrost gets artificially truncated, and counting that truncated length
        as a short cycle is a false positive. Sampling the mode only at run
        start - as this did originally - misses both cases entirely.

        Also latches the most recent thermostat reading, which is what
        classifies the *next* stop (see _classify_stop).

        Safe to call on every tick; a no-op when no run is in progress."""
        if thermostat is not None:
            self.last_thermostat = thermostat
        if self.compressor_on_since is None:
            return
        if mode == DHW_MODE_VALUE:
            self.current_run_dhw = True
        if self._is_excluded(mode, defrost):
            self.current_run_excluded = True

    def _in_post_dhw_blackout(self, now: datetime) -> bool:
        if self.last_dhw_end is None:
            return False
        elapsed_min = (now - self.last_dhw_end).total_seconds() / 60.0
        return elapsed_min < self.post_dhw_blackout_minutes

    def _classify_stop(self) -> str:
        """Why did the compressor just stop?

        The thermostat signal is latched on every sample, so at the moment the
        frequency hits zero `last_thermostat` holds the most recent reading. If
        the thermostat has opened, the room reached target and the unit was told
        to stop - nothing to do with turndown. If it is still calling for heat
        and the compressor stopped anyway, the unit decided it could not turn
        down any further, which is the case this app addresses."""
        if (self.overshoot_turndown_k > 0 and self.recent_overshoot
                and max(self.recent_overshoot) >= self.overshoot_turndown_k):
            return CAUSE_TURNDOWN
        if self.last_thermostat is None:
            return CAUSE_UNKNOWN
        return CAUSE_THERMOSTAT if not self.last_thermostat else CAUSE_TURNDOWN

    def on_freq_sample(self, now: datetime, freq: float, mode: str | None,
                       outdoor: float | None, defrost: bool = False,
                       thermostat: bool | None = None,
                       overshoot_k: float | None = None):
        if thermostat is not None:
            self.last_thermostat = thermostat
        if freq > 0 and overshoot_k is not None:
            self.recent_overshoot.append(overshoot_k)

        is_on = freq > 0
        was_on = self.compressor_on_since is not None

        if is_on and not was_on:
            self.compressor_on_since = now
            self.current_run_mode = mode
            self.current_run_dhw = mode == DHW_MODE_VALUE
            self.current_run_excluded = (
                self._is_excluded(mode, defrost) or self._in_post_dhw_blackout(now)
            )
        elif is_on and was_on:
            self.note_conditions(mode, defrost)
        elif was_on and not is_on:
            self._end_run(now, outdoor)

    def _end_run(self, now: datetime, outdoor: float | None):
        duration_min = (now - self.compressor_on_since).total_seconds() / 60.0
        excluded = self.current_run_excluded
        was_dhw = self.current_run_dhw
        self.compressor_on_since = None
        self.current_run_mode = None
        self.current_run_excluded = False
        self.current_run_dhw = False

        # Remember when heat last went into the tank, so the recovery runs that
        # follow are not read as cycling. Keyed on DHW specifically, not on
        # `excluded` in general: a defrost-excluded or blackout-excluded run
        # must not extend the blackout, or a cycling spell would ratchet the
        # window forward indefinitely and suppress every real detection.
        if was_dhw:
            self.last_dhw_end = now

        if excluded:
            return

        cause = self._classify_stop()
        self.recent_overshoot.clear()
        is_short = duration_min <= self.short_run_minutes
        counted = is_short and (
            cause == CAUSE_TURNDOWN or not self.require_turndown_cause
        )
        self.runs.append(
            Run(now, duration_min, is_short, outdoor, cause=cause, counted=counted)
        )
        self._prune(now)
        self._evaluate(now)

    def note_dhw_end(self, now: datetime):
        """Record a DHW run ending even when this detector never saw the run
        itself (e.g. the app started mid-DHW). Idempotent."""
        self.last_dhw_end = now

    def _prune(self, now: datetime):
        cutoff = now - timedelta(hours=self.rolling_window_hours)
        while self.runs and self.runs[0].end < cutoff:
            self.runs.popleft()

    def short_count(self) -> int:
        """Short runs in the window that this app could actually act on."""
        return sum(1 for r in self.runs if r.counted)

    def short_count_raw(self) -> int:
        """Every short run in the window, whatever stopped it. Exposed for the
        status sensor so the gap between this and short_count() is visible -
        that gap is the measure of how much of the apparent cycling is
        thermostat-driven and therefore not this app's problem."""
        return sum(1 for r in self.runs if r.is_short)

    def cause_counts(self) -> dict:
        out = {CAUSE_TURNDOWN: 0, CAUSE_THERMOSTAT: 0, CAUSE_UNKNOWN: 0}
        for r in self.runs:
            if r.is_short:
                out[r.cause] = out.get(r.cause, 0) + 1
        return out

    def _quiet_since(self, now: datetime) -> float:
        last_short = None
        for r in self.runs:
            if r.counted:
                last_short = r.end
        if last_short is None:
            return self.rolling_window_hours
        return (now - last_short).total_seconds() / 3600.0

    def _evaluate(self, now: datetime):
        short_count = self.short_count()
        cooldown_elapsed = (
            self.last_adjustment is None
            or (now - self.last_adjustment).total_seconds()
            >= self.adjustment_cooldown_hours * 3600
        )

        if short_count >= self.short_run_threshold and cooldown_elapsed:
            target = min(self.offset + self.step_c, self.max_offset_c)
            if target > self.offset:
                if self.raise_blocked:
                    self._suppress(now, "raise", self.raise_blocked)
                    return
                self._record_decision(
                    now, "raise", target, short_count,
                    f"{short_count} turndown-driven short runs in "
                    f"{self.rolling_window_hours}h window",
                )
            return

        if self.offset > self.min_offset_c and cooldown_elapsed:
            if self._quiet_since(now) >= self.recovery_quiet_hours:
                if self.lower_blocked:
                    self._suppress(now, "lower", self.lower_blocked)
                    return
                target = max(self.offset - self.step_c, self.min_offset_c)
                self._record_decision(
                    now, "lower", target, short_count,
                    f"no short cycling for {self.recovery_quiet_hours}h+",
                )

    def _suppress(self, now, kind, reason):
        # Collapse repeats so a long backoff does not flood the list.
        if self.suppressed and self.suppressed[-1][1:] == (kind, reason):
            return
        self.suppressed.append((now, kind, reason))

    def _record_decision(self, now, kind, target, short_count, reason):
        self.decisions.append(
            Decision(now, kind, self.offset, target, short_count, reason)
        )
        self.offset = target
        self.last_adjustment = now


# ---------------------------------------------------------------------------
# Setback coexistence (REVIEW.md finding 2c)
#
# climate.altherma_leaving_water_offset is written by TWO parties: this app and
# the owner's Onecta setback schedule (~4x/day, absolute values, e.g. 0 -> -2
# -> 0). The schedule writes absolute values, so it silently wipes any nudge
# this app applied. The model here:
#
#     entity value  =  baseline (owned by the external writer)  +  nudge (ours)
#
# Everything below is pure (no HA, no clock, no I/O): state in, state out, so
# whole days of setback transitions can be simulated in tests. The app wiring
# only reads the entity, calls these, and performs the write the plan says.
# ---------------------------------------------------------------------------

EV_INIT = "init"
EV_STEADY = "steady"
EV_SETTLING = "settling"              # our write not visible yet, inside settle window
EV_CONFIRMED = "confirmed"            # our write landed
EV_WRITE_FAILED = "write_failed"      # our write never landed; nudge reverted
EV_SETBACK_START = "setback_start"    # external drop >= setback_min_step_c
EV_SETBACK_END = "setback_end"        # external rise >= setback_min_step_c
EV_NUDGE_WIPED = "nudge_wiped"        # external write erased our nudge, baseline ~same
EV_EXTERNAL = "external_change"       # small external change, baseline adopted
EV_UNREADABLE = "unreadable"

# Events meaning an external writer has just acted on the entity.
EXTERNAL_EVENTS = frozenset(
    {EV_SETBACK_START, EV_SETBACK_END, EV_NUDGE_WIPED, EV_EXTERNAL}
)


@dataclass(frozen=True)
class CoexistConfig:
    # An external change at least this large (K) is a setback transition:
    # a drop is a setback start, a rise is a setback end. The reference
    # schedule moves 2 K. NOTE: a manual change is indistinguishable from the
    # schedule and gets the same (conservative) treatment.
    setback_min_step_c: float = 0.5
    offset_tolerance_c: float = 0.05
    # Our writes take ~20 s to land on the unit (measured); wait this long
    # before declaring a write failed.
    settle_seconds: float = 120.0
    # Raises are suppressed for this long after a setback ENDS. Measured on the
    # reference house: the 3 h after a setback is the LEAST cycling-prone
    # running there is (33.3% short runs vs 48.8%, median run 25 vs 10 min),
    # so there is little to fix, and the schedule's own recovery is doing the
    # job this app exists to do.
    backoff_after_setback_end_hours: float = 3.0
    backoff_after_setback_start_minutes: float = 30.0
    # Do not raise while the setback is in force: it is a deliberate thermal
    # deficit. If False, only the start/end windows apply.
    backoff_during_setback: bool = True
    # No write of any kind this soon after an external change: never race a
    # transition that may still be propagating (Onecta is cloud-mediated).
    transition_guard_minutes: float = 10.0
    # Fail closed: if the entity has not been read successfully this recently,
    # no writes.
    offset_max_age_minutes: float = 10.0
    # Optional: treat a baseline at or below this as "in setback" even if the
    # start transition was never seen (e.g. AppDaemon restarted mid-setback).
    # None = learn only from observed transitions.
    setback_below_c: float | None = None
    # Absolute entity-value bounds, applied after baseline + nudge.
    abs_min_offset_c: float = -5.0
    abs_max_offset_c: float = 5.0


@dataclass(frozen=True)
class PendingWrite:
    target_total: float
    prior_total: float
    prior_nudge: float
    ts: datetime


@dataclass(frozen=True)
class OffsetState:
    baseline: float | None = None      # externally owned part of the entity value
    nudge: float = 0.0                 # our part, as believed applied
    last_read: datetime | None = None  # last successful read of the entity
    pending: PendingWrite | None = None
    last_external_change: datetime | None = None
    last_setback_start: datetime | None = None
    last_setback_end: datetime | None = None


@dataclass(frozen=True)
class Observation:
    event: str
    state: OffsetState
    detail: str = ""


@dataclass(frozen=True)
class WritePlan:
    action: str                 # "write" | "hold"
    reason: str
    target_total: float | None = None   # absolute value to put on the entity
    nudge: float | None = None          # resulting nudge


def _valid(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def observe_offset(state: OffsetState, observed, now: datetime,
                   cfg: CoexistConfig = CoexistConfig()) -> Observation:
    """Fold one reading of the entity into the state and say what happened.

    `observed` is the entity's current offset, or None/NaN/non-numeric if it
    could not be read (state is then returned untouched and last_read does NOT
    advance, so staleness eventually blocks writes).

    The key assumption, taken from the measured schedule: the external writer
    sets ABSOLUTE values. Any reading that disagrees with baseline + nudge is
    therefore an external write; it replaces the baseline and erases our nudge
    (the nudge is gone from the entity, so our model must drop it too)."""
    if not _valid(observed):
        return Observation(EV_UNREADABLE, state, "offset entity unreadable")
    observed = float(observed)
    tol = cfg.offset_tolerance_c
    state = replace(state, last_read=now)

    if state.baseline is None:
        return Observation(
            EV_INIT, replace(state, baseline=observed, nudge=0.0),
            f"adopted {observed:+.2f} as baseline (any pre-existing nudge of ours "
            f"is indistinguishable and is treated as part of it)",
        )

    p = state.pending
    if p is not None:
        if _close(observed, p.target_total, tol):
            return Observation(EV_CONFIRMED, replace(state, pending=None),
                               f"write to {p.target_total:+.2f} confirmed")
        if _close(observed, p.prior_total, tol):
            if (now - p.ts).total_seconds() < cfg.settle_seconds:
                return Observation(EV_SETTLING, state, "write not visible yet")
            return Observation(
                EV_WRITE_FAILED,
                replace(state, pending=None, nudge=p.prior_nudge),
                f"write to {p.target_total:+.2f} never landed; nudge reverted "
                f"to {p.prior_nudge:+.2f}",
            )
        # Neither value: someone else wrote while ours was in flight. Fall
        # through and treat it as external; the pending write is moot.
        expected = p.target_total
    else:
        expected = state.baseline + state.nudge
        if _close(observed, expected, tol):
            return Observation(EV_STEADY, state)

    delta = observed - state.baseline
    had_nudge = abs(state.nudge) > tol
    new = replace(state, baseline=observed, nudge=0.0, pending=None,
                  last_external_change=now)
    if delta <= -cfg.setback_min_step_c:
        return Observation(EV_SETBACK_START, replace(new, last_setback_start=now),
                           f"baseline {state.baseline:+.2f} -> {observed:+.2f}")
    if delta >= cfg.setback_min_step_c:
        return Observation(EV_SETBACK_END, replace(new, last_setback_end=now),
                           f"baseline {state.baseline:+.2f} -> {observed:+.2f}")
    if had_nudge:
        return Observation(EV_NUDGE_WIPED, new,
                           f"entity {observed:+.2f} != expected {expected:+.2f}; "
                           f"our nudge {state.nudge:+.2f} was overwritten")
    return Observation(EV_EXTERNAL, new,
                       f"baseline {state.baseline:+.2f} -> {observed:+.2f}")


def in_setback(state: OffsetState, cfg: CoexistConfig = CoexistConfig()) -> bool:
    if state.baseline is None:
        return False
    if cfg.setback_below_c is not None and state.baseline <= cfg.setback_below_c:
        return True
    s, e = state.last_setback_start, state.last_setback_end
    return s is not None and (e is None or s > e)


@dataclass(frozen=True)
class Backoff:
    write_blocked: str | None    # blocks every write (raise and lower)
    raise_blocked: str | None    # blocks raises only (superset of write_blocked)


def _minutes_since(t: datetime | None, now: datetime) -> float | None:
    return None if t is None else (now - t).total_seconds() / 60.0


def actuation_block(state: OffsetState, now: datetime,
                    cfg: CoexistConfig = CoexistConfig()) -> Backoff:
    """Why (if at all) the app must not write right now.

    Two tiers. `write_blocked` is about not racing the external writer or
    acting on a signal we cannot trust, and stops lowers as well as raises.
    `raise_blocked` adds the policy windows around a setback: raising is
    withheld during the setback and for a window after each transition, but
    lowering (moving back toward the schedule's own value) is still allowed
    outside the transition guard."""
    if state.baseline is None or state.last_read is None:
        return Backoff("offset never read", "offset never read")
    age = _minutes_since(state.last_read, now)
    if age > cfg.offset_max_age_minutes:
        r = f"offset reading stale ({age:.0f} min old)"
        return Backoff(r, r)
    if state.pending is not None:
        r = "own write still in flight"
        return Backoff(r, r)
    since_ext = _minutes_since(state.last_external_change, now)
    if since_ext is not None and since_ext < cfg.transition_guard_minutes:
        r = f"external change {since_ext:.0f} min ago (transition guard)"
        return Backoff(r, r)

    if cfg.backoff_during_setback and in_setback(state, cfg):
        return Backoff(None, "setback in force")
    since_start = _minutes_since(state.last_setback_start, now)
    if since_start is not None and since_start < cfg.backoff_after_setback_start_minutes:
        return Backoff(None, f"{since_start:.0f} min after setback start")
    since_end = _minutes_since(state.last_setback_end, now)
    if since_end is not None and since_end < cfg.backoff_after_setback_end_hours * 60:
        return Backoff(None, f"{since_end / 60:.1f} h after setback end")
    return Backoff(None, None)


def plan_write(state: OffsetState, desired_nudge: float, kind: str,
               now: datetime, cfg: CoexistConfig = CoexistConfig()) -> WritePlan:
    """Turn a detector decision (a desired NUDGE) into an absolute entity write,
    relative to the CURRENT baseline, or a hold with the reason.

    Always computed from the baseline as last observed, never from a value
    remembered from before a transition, so a setback that changed underneath
    the app cannot cause a stale absolute to be written."""
    bo = actuation_block(state, now, cfg)
    if bo.write_blocked:
        return WritePlan("hold", bo.write_blocked)
    if kind == "raise" and bo.raise_blocked:
        return WritePlan("hold", bo.raise_blocked)
    if not _valid(desired_nudge):
        return WritePlan("hold", "desired nudge invalid")
    total = state.baseline + desired_nudge
    clamped = min(max(total, cfg.abs_min_offset_c), cfg.abs_max_offset_c)
    nudge = clamped - state.baseline
    if kind == "raise" and nudge <= state.nudge + cfg.offset_tolerance_c:
        return WritePlan("hold", f"absolute ceiling {cfg.abs_max_offset_c:+.1f} reached")
    if _close(nudge, state.nudge, cfg.offset_tolerance_c):
        return WritePlan("hold", "no change needed")
    return WritePlan("write", f"{kind}: baseline {state.baseline:+.2f} + nudge {nudge:+.2f}",
                     target_total=clamped, nudge=nudge)


def record_write(state: OffsetState, plan: WritePlan, now: datetime) -> OffsetState:
    """Call after performing a 'write' plan (live mode only)."""
    assert plan.action == "write"
    return replace(
        state, nudge=plan.nudge,
        pending=PendingWrite(plan.target_total, state.baseline + state.nudge,
                             state.nudge, now),
    )


def ratelimit_ok(remaining, floor: float, require_signal: bool = True) -> bool:
    """Onecta daily call budget. Fails closed on an unreadable budget."""
    if not _valid(remaining):
        return not require_signal
    return remaining >= floor



def turndown_margin(ua_w_per_k: float, room_c: float, outdoor_c: float, gains_w: float,
                    min_output_kw: float) -> dict:
    """Can the compressor match the house's heat demand right now, or must it cycle?

    demand = UA x (room - outdoor) - useful gains. Below the compressor's minimum modulated output the unit cannot
    follow the load by modulating, so it runs at minimum and stops (a short cycle). All of this is observation: it does
    not feed any decision.

    Returns margin_kw (demand - minimum, negative = must cycle), duty (share of time at minimum needed, 0-1) and
    turndown_outdoor_c (the outdoor temperature above which cycling is unavoidable at this room temperature)."""
    ua = max(1.0, ua_w_per_k)
    demand_kw = max(0.0, ua * (room_c - outdoor_c) - gains_w) / 1000.0
    minimum = max(0.1, min_output_kw)
    return {
        "demand_kw": round(demand_kw, 2),
        "margin_kw": round(demand_kw - minimum, 2),
        "duty": round(min(1.0, demand_kw / minimum), 2),
        "turndown_outdoor_c": round(room_c - (minimum * 1000.0 + gains_w) / ua, 1),
    }
