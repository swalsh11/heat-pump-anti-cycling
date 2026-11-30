"""Pure-Python short-cycle detection + curve-offset decision logic, no
Home Assistant / AppDaemon dependency, so it can be driven live by
anti_short_cycle.py or replayed offline against recorder history by
tests/replay.py against the same code path.

See anti_short_cycle.py's module docstring for the mechanism this encodes.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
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

    runs: deque = field(default_factory=deque)
    compressor_on_since: datetime | None = field(default=None, init=False)
    current_run_mode: str | None = field(default=None, init=False)
    current_run_excluded: bool = field(default=False, init=False)
    current_run_dhw: bool = field(default=False, init=False)
    last_dhw_end: datetime | None = field(default=None, init=False)
    last_thermostat: bool | None = field(default=None, init=False)
    last_adjustment: datetime | None = field(default=None, init=False)
    offset: float = 0.0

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
        if self.last_thermostat is None:
            return CAUSE_UNKNOWN
        return CAUSE_THERMOSTAT if not self.last_thermostat else CAUSE_TURNDOWN

    def on_freq_sample(self, now: datetime, freq: float, mode: str | None,
                       outdoor: float | None, defrost: bool = False,
                       thermostat: bool | None = None):
        if thermostat is not None:
            self.last_thermostat = thermostat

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
                self._record_decision(
                    now, "raise", target, short_count,
                    f"{short_count} turndown-driven short runs in "
                    f"{self.rolling_window_hours}h window",
                )
            return

        if self.offset > self.min_offset_c and cooldown_elapsed:
            if self._quiet_since(now) >= self.recovery_quiet_hours:
                target = max(self.offset - self.step_c, self.min_offset_c)
                self._record_decision(
                    now, "lower", target, short_count,
                    f"no short cycling for {self.recovery_quiet_hours}h+",
                )

    def _record_decision(self, now, kind, target, short_count, reason):
        self.decisions.append(
            Decision(now, kind, self.offset, target, short_count, reason)
        )
        self.offset = target
        self.last_adjustment = now
