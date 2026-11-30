"""Synthetic unit tests for core.ShortCycleDetector, independent of any real
house data (tests/replay.py covers the real-data backtest). Run with:
    python3 tests/test_core.py
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps" / "anti_short_cycle"))
from core import ShortCycleDetector

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def run(detector, events):
    """events: list of (minutes_from_T0, freq, mode, outdoor)"""
    for mins, freq, mode, outdoor in events:
        detector.on_freq_sample(T0 + timedelta(minutes=mins), freq, mode, outdoor)


def short_run(detector, start_min, duration_min=3, mode="Heating"):
    run(detector, [
        (start_min, 50, mode, 5.0),
        (start_min + duration_min, 0, mode, 5.0),
    ])


def test_no_action_below_threshold():
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(3):
        short_run(d, i * 20)
    assert d.short_count() == 3
    assert len(d.decisions) == 0
    print("ok: no_action_below_threshold")


def test_raises_above_threshold():
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(5):
        short_run(d, i * 20)
    assert len(d.decisions) == 1
    assert d.decisions[0].kind == "raise"
    assert d.offset == 1.0
    print("ok: raises_above_threshold")


def test_dhw_excluded():
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(10):
        short_run(d, i * 20, mode="DHW")
    assert d.short_count() == 0
    assert len(d.decisions) == 0
    print("ok: dhw_excluded")


def test_dhw_midrun_excluded():
    """A space-heating run interrupted by DHW is truncated - counting that
    truncated length as a short cycle is a false positive."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(10):
        base = i * 20
        # starts clean, DHW cuts in mid-run, compressor stops shortly after
        run(d, [(base, 50, "Heating", 5.0)])
        run(d, [(base + 1, 50, "DHW", 5.0)])       # mid-run sample, still on
        run(d, [(base + 3, 0, "DHW", 5.0)])        # stops
    assert d.short_count() == 0, "DHW-interrupted runs must not count"
    assert len(d.decisions) == 0
    print("ok: dhw_midrun_excluded")


def test_defrost_midrun_excluded():
    """A defrost stops and restarts the compressor - not a short cycle."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(10):
        base = i * 20
        run(d, [(base, 50, "Heating", 2.0)])
        d.note_conditions("Heating", defrost=True)  # defrost begins mid-run
        run(d, [(base + 3, 0, "Heating", 2.0)])
    assert d.short_count() == 0, "defrost-interrupted runs must not count"
    assert len(d.decisions) == 0
    print("ok: defrost_midrun_excluded")


def test_clean_run_still_counts_after_exclusion_reset():
    """The exclusion flag must not leak from one run into the next."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    # one DHW-contaminated run first
    run(d, [(0, 50, "Heating", 5.0)])
    run(d, [(1, 50, "DHW", 5.0)])
    run(d, [(3, 0, "DHW", 5.0)])
    assert d.short_count() == 0
    # then four clean short runs - these must count
    for i in range(4):
        short_run(d, 20 + i * 20)
    assert d.short_count() == 4, "clean runs after an excluded one must count"
    print("ok: clean_run_still_counts_after_exclusion_reset")


def test_bounded_at_max_offset():
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3,
                            max_offset_c=2.0, adjustment_cooldown_hours=0)
    # Force many separate threshold-crossing windows by spacing clusters
    # far enough apart that each is independently evaluated.
    for cluster in range(5):
        base = cluster * 300  # 5h apart, clears the 3h window each time
        for i in range(5):
            short_run(d, base + i * 20)
    assert d.offset <= 2.0
    print("ok: bounded_at_max_offset")


def test_recovers_after_quiet_period():
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3,
                            adjustment_cooldown_hours=1, recovery_quiet_hours=2)
    for i in range(5):
        short_run(d, i * 20)
    assert d.offset == 1.0
    # A normal run well past both the 1h cooldown and the 2h quiet period,
    # with no short runs in between.
    run(d, [
        (260, 50, "Heating", 8.0),
        (300, 0, "Heating", 8.0),   # 40 min normal run at +260..300 min
    ])
    assert any(dec.kind == "lower" for dec in d.decisions)
    assert d.offset == 0.0
    print("ok: recovers_after_quiet_period")


if __name__ == "__main__":
    test_no_action_below_threshold()
    test_raises_above_threshold()
    test_dhw_excluded()
    test_dhw_midrun_excluded()
    test_defrost_midrun_excluded()
    test_clean_run_still_counts_after_exclusion_reset()
    test_bounded_at_max_offset()
    test_recovers_after_quiet_period()
    print("all tests passed")
