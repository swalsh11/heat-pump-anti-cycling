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


@dataclass
class Run:
    end: datetime
    duration_min: float
    is_short: bool
    outdoor: float | None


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

    runs: deque = field(default_factory=deque)
    compressor_on_since: datetime | None = field(default=None, init=False)
    current_run_mode: str | None = field(default=None, init=False)
    current_run_excluded: bool = field(default=False, init=False)
    last_adjustment: datetime | None = field(default=None, init=False)
    offset: float = 0.0

    decisions: list = field(default_factory=list)

    @staticmethod
    def _is_excluded(mode: str | None, defrost: bool) -> bool:
        return mode == DHW_MODE_VALUE or bool(defrost)

    def note_conditions(self, mode: str | None, defrost: bool = False):
        """Mark the in-progress run as not-clean-space-heating if it touches DHW
        or a defrost at ANY point, not just at its first sample.

        A run interrupted mid-way by a DHW call (3-way valve diverts) or by a
        defrost gets artificially truncated, and counting that truncated length
        as a short cycle is a false positive. Sampling the mode only at run
        start - as this did originally - misses both cases entirely.

        Safe to call on every tick; a no-op when no run is in progress."""
        if self.compressor_on_since is not None and self._is_excluded(mode, defrost):
            self.current_run_excluded = True

    def on_freq_sample(self, now: datetime, freq: float, mode: str | None,
                       outdoor: float | None, defrost: bool = False):
        is_on = freq > 0
        was_on = self.compressor_on_since is not None

        if is_on and not was_on:
            self.compressor_on_since = now
            self.current_run_mode = mode
            self.current_run_excluded = self._is_excluded(mode, defrost)
        elif is_on and was_on:
            self.note_conditions(mode, defrost)
        elif was_on and not is_on:
            self._end_run(now, outdoor)

    def _end_run(self, now: datetime, outdoor: float | None):
        duration_min = (now - self.compressor_on_since).total_seconds() / 60.0
        excluded = self.current_run_excluded
        self.compressor_on_since = None
        self.current_run_mode = None
        self.current_run_excluded = False

        if excluded:
            return

        is_short = duration_min <= self.short_run_minutes
        self.runs.append(Run(now, duration_min, is_short, outdoor))
        self._prune(now)
        self._evaluate(now)

    def _prune(self, now: datetime):
        cutoff = now - timedelta(hours=self.rolling_window_hours)
        while self.runs and self.runs[0].end < cutoff:
            self.runs.popleft()

    def short_count(self) -> int:
        return sum(1 for r in self.runs if r.is_short)

    def _quiet_since(self, now: datetime) -> float:
        last_short = None
        for r in self.runs:
            if r.is_short:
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
                    f"{short_count} short runs in {self.rolling_window_hours}h window",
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
