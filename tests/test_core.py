"""Synthetic unit tests for core.ShortCycleDetector, independent of any real
house data (tests/replay.py covers the real-data backtest). Run with:
    python3 tests/test_core.py
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "anti_short_cycle"))
from core import (CAUSE_THERMOSTAT, CAUSE_TURNDOWN, CAUSE_UNKNOWN,
                  ShortCycleDetector)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def run(detector, events, thermostat=True):
    """events: list of (minutes_from_T0, freq, mode, outdoor)

    `thermostat` defaults to True (room still calling for heat) so that stops
    classify as turndown-driven - the case the app is designed for. Pass False
    to model a thermostat-satisfied stop, or None for an unreadable signal."""
    for mins, freq, mode, outdoor in events:
        detector.on_freq_sample(T0 + timedelta(minutes=mins), freq, mode, outdoor,
                                thermostat=thermostat)


def short_run(detector, start_min, duration_min=3, mode="Heating", thermostat=True):
    run(detector, [
        (start_min, 50, mode, 5.0),
        (start_min + duration_min, 0, mode, 5.0),
    ], thermostat=thermostat)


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
    """The exclusion flag must not leak from one run into the next.

    Blackout disabled here so this tests only flag leakage - the post-DHW
    blackout has its own tests below, and would otherwise also suppress the
    first of the clean runs and confound this one."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3,
                           post_dhw_blackout_minutes=0)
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


def test_post_dhw_recovery_runs_excluded():
    """Short runs in the minutes after a DHW run are tank-residual-heat
    artefacts, not cycling. Reference house 2026-11-30: DHW ended 06:29, then
    4-minute runs at 06:33 and 06:41, then a clean 65-minute run from 06:49
    under identical outdoor/room conditions. Those short runs carry
    mode == "Heating" and defrost off throughout, so only elapsed-time-since-DHW
    can exclude them."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3,
                           post_dhw_blackout_minutes=20)
    # a DHW run ending at t=30
    run(d, [(0, 50, "DHW", 12.0), (30, 0, "DHW", 12.0)])
    # four short runs inside the blackout window
    for i in range(4):
        short_run(d, 34 + i * 4, duration_min=2)
    assert d.short_count() == 0, "post-DHW recovery runs must not count"
    assert len(d.decisions) == 0
    print("ok: post_dhw_recovery_runs_excluded")


def test_short_runs_count_again_after_blackout_expires():
    """The blackout must expire, and must not be extended by the excluded runs
    themselves - otherwise one DHW call would suppress detection indefinitely
    through a whole cycling spell."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3,
                           post_dhw_blackout_minutes=20)
    run(d, [(0, 50, "DHW", 12.0), (30, 0, "DHW", 12.0)])
    for i in range(3):                      # inside blackout, ignored
        short_run(d, 34 + i * 4, duration_min=2)
    for i in range(4):                      # well past it, must count
        short_run(d, 60 + i * 10, duration_min=2)
    assert d.short_count() == 4, f"expected 4 countable, got {d.short_count()}"
    assert len(d.decisions) == 1
    print("ok: short_runs_count_again_after_blackout_expires")


def test_thermostat_stops_not_counted():
    """A stop with the thermostat already satisfied is the room reaching target.
    Raising flow temp SHORTENS that on-period, so counting it would make the app
    chase its own tail up to the ceiling (REVIEW.md finding 1)."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(10):
        short_run(d, i * 15, thermostat=False)
    assert d.short_count() == 0, "thermostat-driven stops must not be actionable"
    assert d.short_count_raw() == 10, "but they must still be visible"
    assert d.cause_counts()[CAUSE_THERMOSTAT] == 10
    assert len(d.decisions) == 0
    print("ok: thermostat_stops_not_counted")


def test_unknown_cause_fails_closed():
    """No thermostat signal = no classification = no action. Failing closed is
    deliberate; acting on an unclassified stop is the runaway case."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(10):
        short_run(d, i * 15, thermostat=None)
    assert d.short_count() == 0
    assert d.cause_counts()[CAUSE_UNKNOWN] == 10
    assert len(d.decisions) == 0
    print("ok: unknown_cause_fails_closed")


def test_require_turndown_cause_can_be_disabled():
    """Opt-out for installations where the unit's own LWT logic holds start/stop
    authority (control_mode = leavingWaterTemperature), so every stop is a
    turndown stop and there is no thermostat signal to read."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3,
                           require_turndown_cause=False)
    for i in range(5):
        short_run(d, i * 20, thermostat=None)
    assert d.short_count() == 5
    assert len(d.decisions) == 1
    print("ok: require_turndown_cause_can_be_disabled")


def test_turndown_stops_are_classified():
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(5):
        short_run(d, i * 20, thermostat=True)
    assert d.cause_counts()[CAUSE_TURNDOWN] == 5
    assert all(r.cause == CAUSE_TURNDOWN for r in d.runs)
    assert d.decisions[0].kind == "raise"
    print("ok: turndown_stops_are_classified")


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


def overshoot_run(detector, start_min, duration_min, overshoot, thermostat=False):
    for mins, freq in ((start_min, 50), (start_min + duration_min - 1, 50), (start_min + duration_min, 0)):
        detector.on_freq_sample(T0 + timedelta(minutes=mins), freq, "Heating", 5.0,
                                thermostat=thermostat, overshoot_k=overshoot)


def test_overshoot_stop_is_turndown_despite_thermostat_reading():
    """2026-12-01 field data: 3-min runs ending with the water 1-1.5 K over
    setpoint while the room moved 0.1 K were latched as thermostat stops."""
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(4):
        overshoot_run(d, i * 15, 3, overshoot=1.3, thermostat=False)
    assert d.cause_counts()[CAUSE_TURNDOWN] == 4
    assert d.short_count() == 4
    print("ok: overshoot_stop_is_turndown")


def test_small_overshoot_keeps_thermostat_label_and_can_be_disabled():
    d = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3)
    for i in range(4):
        overshoot_run(d, i * 15, 3, overshoot=0.2, thermostat=False)
    assert d.cause_counts()[CAUSE_THERMOSTAT] == 4 and d.short_count() == 0
    d2 = ShortCycleDetector(short_run_threshold=4, rolling_window_hours=3, overshoot_turndown_k=0)
    for i in range(4):
        overshoot_run(d2, i * 15, 3, overshoot=2.0, thermostat=False)
    assert d2.cause_counts()[CAUSE_THERMOSTAT] == 4
    print("ok: small_or_disabled_overshoot")


if __name__ == "__main__":
    test_no_action_below_threshold()
    test_raises_above_threshold()
    test_dhw_excluded()
    test_dhw_midrun_excluded()
    test_defrost_midrun_excluded()
    test_clean_run_still_counts_after_exclusion_reset()
    test_post_dhw_recovery_runs_excluded()
    test_short_runs_count_again_after_blackout_expires()
    test_thermostat_stops_not_counted()
    test_unknown_cause_fails_closed()
    test_require_turndown_cause_can_be_disabled()
    test_turndown_stops_are_classified()
    test_overshoot_stop_is_turndown_despite_thermostat_reading()
    test_small_overshoot_keeps_thermostat_label_and_can_be_disabled()
    test_bounded_at_max_offset()
    test_recovers_after_quiet_period()
    print("all tests passed")


def test_turndown_margin():
    from core import turndown_margin
    m = turndown_margin(180.0, 20.0, 5.0, 650.0, 1.8)          # demand = 0.18*15 - 0.65 = 2.05 kW
    assert m["demand_kw"] == 2.05 and m["margin_kw"] == 0.25 and m["duty"] == 1.0
    mild = turndown_margin(180.0, 20.0, 12.0, 650.0, 1.8)      # demand 0.79 kW: well under the minimum
    assert mild["margin_kw"] < 0 and 0.4 < mild["duty"] < 0.5
    assert turndown_margin(180.0, 20.0, 25.0, 650.0, 1.8)["demand_kw"] == 0.0
    assert abs(m["turndown_outdoor_c"] - (20.0 - 2450.0 / 180.0)) < 0.1     # about 6.4 C


def test_design_curve_loader_and_floor():
    import json, pathlib
    import design_curve as dc
    from core import turndown_margin
    txt = (pathlib.Path(__file__).resolve().parents[1] / "docs" / "data" / "ebla06e3v3_ecodesign.json").read_text()
    c = dc.parse_json(txt)
    assert c.max_kw > 6 and not c.estimated_w55
    dc.set_active(c)
    floor = dc.min_output_kw(8.0)
    assert 3.0 <= floor <= 3.5
    m = turndown_margin(180.0, 20.0, 8.0, 650.0, floor)    # demand 1.51 kW, well under the declared floor
    assert m["margin_kw"] < -1.5 and m["turndown_outdoor_c"] < 8.0
    for bad in ("{", "{}", json.dumps({"points": {"W35": {}}})):
        try:
            dc.parse_json(bad)
            assert False
        except dc.DesignDataError:
            pass
    dc.set_active(None)
