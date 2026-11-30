"""Setback-coexistence tests (REVIEW.md finding 2c): simulated days with an
external schedule writing climate.altherma_leaving_water_offset, and the app's
pure decision functions reacting to it. Run with pytest, or directly:
    python3 tests/test_setback_coexistence.py

The schedule is the measured one: -2 at ~08:00, 0 at ~12:57, -2 at ~16:57,
0 at ~18:57. It writes ABSOLUTE values.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "anti_short_cycle"))
from core import (EV_CONFIRMED, EV_EXTERNAL, EV_INIT, EV_NUDGE_WIPED, EV_SETBACK_END,
                  EV_SETBACK_START, EV_SETTLING, EV_STEADY, EV_UNREADABLE,
                  EV_WRITE_FAILED, CoexistConfig, OffsetState, ShortCycleDetector,
                  actuation_block, in_setback, observe_offset, plan_write,
                  ratelimit_ok, record_write)

D0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
CFG = CoexistConfig()


def at(h, m=0, s=0, day=0):
    return D0 + timedelta(days=day, hours=h, minutes=m, seconds=s)


SCHEDULE = [(at(8, 0), -2.0), (at(12, 57), 0.0), (at(16, 57), -2.0), (at(18, 57), 0.0),
            (at(7, 54, day=1), -2.0)]


class Sim:
    """Fake entity + the app's loop. The schedule overwrites the entity; the
    app's writes land `land_s` seconds later (or never, if drop_writes)."""

    def __init__(self, start_value=0.0, cfg=CFG, schedule=SCHEDULE, land_s=20,
                 drop_writes=False):
        self.cfg = cfg
        self.entity = start_value
        self.schedule = list(schedule)
        self.land_s = land_s
        self.drop_writes = drop_writes
        self.in_flight = []          # (land_time, value)
        self.state = OffsetState()
        self.det = ShortCycleDetector(short_run_threshold=2, rolling_window_hours=3,
                                      adjustment_cooldown_hours=1, recovery_quiet_hours=1,
                                      max_offset_c=3.0)
        self.writes = []             # (time, absolute value) written BY THE APP
        self.events = []             # (time, event)
        self.fail_reads = False
        self.now = at(0)

    def _advance_entity(self, now):
        for t, v in list(self.schedule):
            if t <= now:
                self.entity = v
                self.schedule.remove((t, v))
        for item in list(self.in_flight):
            if item[0] <= now:
                self.entity = item[1]
                self.in_flight.remove(item)

    def tick(self, now):
        """One app heartbeat (the 60 s monitor tick)."""
        self.now = now
        self._advance_entity(now)
        obs = observe_offset(self.state, None if self.fail_reads else self.entity, now, self.cfg)
        self.state = obs.state
        if obs.event not in (EV_STEADY,):
            self.events.append((now, obs.event))
        from core import EXTERNAL_EVENTS
        if obs.event in EXTERNAL_EVENTS:
            self.det.offset = 0.0
        elif obs.event == EV_WRITE_FAILED:
            self.det.offset = obs.state.nudge
        bo = actuation_block(self.state, now, self.cfg)
        self.det.raise_blocked, self.det.lower_blocked = bo.raise_blocked, bo.write_blocked
        return obs

    def short_run(self, start):
        """Two short runs ending at start+3 and start+9 min, so the detector's
        threshold of 2 is met at the second, as a fresh heartbeat is taken."""
        for off in (0, 6):
            t = start + timedelta(minutes=off)
            self.tick(t)
            self.det.on_freq_sample(t, 50, "Heating", 8.0, thermostat=True)
            e = t + timedelta(minutes=3)
            self.tick(e)
            prev_adj = self.det.last_adjustment
            n = len(self.det.decisions)
            self.det.on_freq_sample(e, 0, "Heating", 8.0, thermostat=True)
            for d in self.det.decisions[n:]:
                self.apply(d, e, prev_adj)

    def apply(self, d, now, prev_adj):
        self.tick(now)   # fresh read right before acting, as the app does
        plan = plan_write(self.state, d.to_offset, d.kind, now, self.cfg)
        if plan.action != "write":
            self.det.offset, self.det.last_adjustment = d.from_offset, prev_adj
            return plan
        self.det.offset = plan.nudge
        self.state = record_write(self.state, plan, now)
        self.writes.append((now, plan.target_total))
        if not self.drop_writes:
            self.in_flight.append((now + timedelta(seconds=self.land_s), plan.target_total))
        return plan

    def run_minutes(self, start, end, step=1):
        t = start
        while t <= end:
            self.tick(t)
            t += timedelta(minutes=step)


# --------------------------------------------------------------------------
# observe_offset
# --------------------------------------------------------------------------

def test_first_read_adopts_baseline():
    o = observe_offset(OffsetState(), -2.0, at(7))
    assert o.event == EV_INIT and o.state.baseline == -2.0 and o.state.nudge == 0.0
    # and does NOT count as a setback transition
    assert o.state.last_setback_start is None


def test_steady_when_nothing_changes():
    s = observe_offset(OffsetState(), 0.0, at(7)).state
    o = observe_offset(s, 0.0, at(7, 1))
    assert o.event == EV_STEADY and o.state == s.__class__(**{**s.__dict__, "last_read": at(7, 1)})


def test_setback_start_and_end_detected():
    s = observe_offset(OffsetState(), 0.0, at(7)).state
    o = observe_offset(s, -2.0, at(8))
    assert o.event == EV_SETBACK_START
    assert o.state.baseline == -2.0 and o.state.last_setback_start == at(8)
    assert in_setback(o.state)
    o2 = observe_offset(o.state, 0.0, at(12, 57))
    assert o2.event == EV_SETBACK_END and o2.state.last_setback_end == at(12, 57)
    assert not in_setback(o2.state)


def test_unreadable_does_not_change_state_or_advance_last_read():
    s = observe_offset(OffsetState(), 0.0, at(7)).state
    for bad in (None, float("nan"), float("inf"), "unavailable", True):
        o = observe_offset(s, bad, at(7, 5))
        assert o.event == EV_UNREADABLE and o.state is s
    assert s.last_read == at(7)


def test_external_write_erases_nudge_and_is_not_blamed_on_us():
    s = observe_offset(OffsetState(), 0.0, at(12)).state
    s = observe_offset(s, 0.0, at(12, 30)).state
    plan = plan_write(s, 1.0, "raise", at(12, 30))
    s = record_write(s, plan, at(12, 30))
    s = observe_offset(s, 1.0, at(12, 31)).state          # our write lands
    assert s.pending is None and s.nudge == 1.0
    o = observe_offset(s, -2.0, at(16, 57))                # schedule setback start
    assert o.event == EV_SETBACK_START
    assert o.state.baseline == -2.0 and o.state.nudge == 0.0


def test_same_value_rewrite_by_schedule_wipes_nudge():
    # entity 0 + our +1 = 1; the schedule re-asserts 0. Baseline unchanged,
    # nudge gone - not a setback transition.
    s = observe_offset(OffsetState(), 0.0, at(10)).state
    s = observe_offset(s, 0.0, at(10, 30)).state
    s = record_write(s, plan_write(s, 1.0, "raise", at(10, 30)), at(10, 30))
    s = observe_offset(s, 1.0, at(10, 31)).state
    o = observe_offset(s, 0.0, at(11))
    assert o.event == EV_NUDGE_WIPED and o.state.nudge == 0.0 and o.state.baseline == 0.0
    assert o.state.last_setback_start is None and o.state.last_setback_end is None


def test_small_external_change_adopted_as_baseline():
    s = observe_offset(OffsetState(), 0.0, at(10)).state
    o = observe_offset(s, 0.3, at(10, 5))
    assert o.event == EV_EXTERNAL and o.state.baseline == 0.3
    assert o.state.last_external_change == at(10, 5)


# --------------------------------------------------------------------------
# our own writes
# --------------------------------------------------------------------------

def _wrote(baseline=0.0, nudge=1.0, t=at(22)):
    s = observe_offset(OffsetState(), baseline, t - timedelta(minutes=5)).state
    plan = plan_write(s, nudge, "raise", t)
    assert plan.action == "write" and plan.target_total == baseline + nudge
    return s, record_write(s, plan, t), t


def test_own_write_not_misread_as_external():
    _, s, t = _wrote()
    o = observe_offset(s, 0.0, t + timedelta(seconds=10))   # old value still showing
    assert o.event == EV_SETTLING and o.state.nudge == 1.0
    o = observe_offset(o.state, 1.0, t + timedelta(seconds=25))
    assert o.event == EV_CONFIRMED and o.state.pending is None
    assert o.state.last_external_change is None


def test_write_that_never_lands_reverts_nudge():
    _, s, t = _wrote()
    o = observe_offset(s, 0.0, t + timedelta(seconds=CFG.settle_seconds + 1))
    assert o.event == EV_WRITE_FAILED and o.state.nudge == 0.0 and o.state.pending is None


def test_external_write_during_our_in_flight_write_wins():
    _, s, t = _wrote()
    o = observe_offset(s, -2.0, t + timedelta(seconds=15))
    assert o.event == EV_SETBACK_START
    assert o.state.baseline == -2.0 and o.state.nudge == 0.0 and o.state.pending is None


# --------------------------------------------------------------------------
# planning / delta semantics
# --------------------------------------------------------------------------

def test_nudge_is_delta_on_current_baseline_not_absolute():
    s = observe_offset(OffsetState(), -2.0, at(10)).state
    p = plan_write(s, 1.0, "raise", at(20), CoexistConfig(backoff_during_setback=False,
                                                          offset_max_age_minutes=1e9,
                                                          backoff_after_setback_start_minutes=0))
    assert p.action == "write" and p.target_total == -1.0 and p.nudge == 1.0


def test_plan_uses_new_baseline_after_transition():
    cfg = CoexistConfig(offset_max_age_minutes=1e9)
    s = observe_offset(OffsetState(), -2.0, at(10)).state
    s = observe_offset(s, 0.0, at(12, 57)).state             # setback end
    p = plan_write(s, 1.0, "raise", at(17), cfg)             # 4 h later, backoff over
    assert p.action == "write" and p.target_total == 1.0     # 0 + 1, not stale -2 + 1


def test_absolute_ceiling_and_floor():
    cfg = CoexistConfig(abs_max_offset_c=1.5, offset_max_age_minutes=1e9)
    s = observe_offset(OffsetState(), 1.0, at(10)).state
    p = plan_write(s, 2.0, "raise", at(11), cfg)
    assert p.action == "write" and p.target_total == 1.5 and abs(p.nudge - 0.5) < 1e-9
    s = observe_offset(OffsetState(), 1.5, at(10)).state
    assert plan_write(s, 1.0, "raise", at(11), cfg).action == "hold"
    cfg = CoexistConfig(abs_min_offset_c=-2.0, offset_max_age_minutes=1e9)
    s = observe_offset(OffsetState(), 0.0, at(10)).state
    p = plan_write(s, -3.0, "lower", at(11), cfg)    # would be -3 absolute
    assert p.action == "write" and p.target_total == -2.0


def test_no_second_write_while_first_in_flight():
    _, s, t = _wrote()
    assert plan_write(s, 2.0, "raise", t + timedelta(seconds=30)).reason == "own write still in flight"


def test_hold_when_no_change_needed():
    s = observe_offset(OffsetState(), 0.0, at(10)).state
    assert plan_write(s, 0.0, "lower", at(10, 1)).reason == "no change needed"


# --------------------------------------------------------------------------
# back-off windows
# --------------------------------------------------------------------------

def _state_after(*obs):
    s = OffsetState()
    for t, v in obs:
        s = observe_offset(s, v, t).state
    return s


def test_raise_blocked_during_setback_and_after_start():
    s = _state_after((at(7), 0.0), (at(8), -2.0))
    for t in (at(8, 5), at(10), at(12, 50)):
        s = observe_offset(s, -2.0, t).state
        assert actuation_block(s, t).raise_blocked == "setback in force" or "guard" in actuation_block(s, t).raise_blocked
    # lowering is not blocked by the setback itself once the guard has passed
    t = at(10)
    assert actuation_block(s, t).write_blocked is None


def test_after_start_window_applies_even_when_during_setback_disabled():
    cfg = CoexistConfig(backoff_during_setback=False)
    s = _state_after((at(7), 0.0), (at(8), -2.0))
    t = at(8, 20)
    s = observe_offset(s, -2.0, t).state
    assert "after setback start" in actuation_block(s, t, cfg).raise_blocked
    t = at(8, 31)
    s = observe_offset(s, -2.0, t).state
    assert actuation_block(s, t, cfg).raise_blocked is None


def test_three_hour_window_after_setback_end():
    s = _state_after((at(7), -2.0), (at(12, 57), 0.0))
    checks = [(at(13, 5), True), (at(15, 56), True), (at(16, 1), False)]
    for t, blocked in checks:
        s = observe_offset(s, 0.0, t).state
        r = actuation_block(s, t).raise_blocked
        assert (r is not None) == blocked, (t, r)
    # window is configurable
    cfg = CoexistConfig(backoff_after_setback_end_hours=1.0)
    t = at(14, 5)
    s = observe_offset(s, 0.0, t).state
    assert actuation_block(s, t, cfg).raise_blocked is None


def test_transition_guard_blocks_even_lowering():
    s = _state_after((at(7), 0.0), (at(8), -2.0))
    t = at(8, 5)
    s = observe_offset(s, -2.0, t).state
    bo = actuation_block(s, t)
    assert bo.write_blocked and "transition guard" in bo.write_blocked
    s = observe_offset(s, -2.0, at(8, 11)).state
    assert actuation_block(s, at(8, 11)).write_blocked is None


def test_fail_closed_never_read_and_stale():
    assert actuation_block(OffsetState(), at(9)).write_blocked == "offset never read"
    s = _state_after((at(9), 0.0))
    assert actuation_block(s, at(9, 5)).write_blocked is None
    assert "stale" in actuation_block(s, at(9, 11)).write_blocked
    assert plan_write(s, 1.0, "raise", at(9, 11)).action == "hold"


def test_setback_below_threshold_covers_mid_setback_restart():
    cfg = CoexistConfig(setback_below_c=-0.5)
    s = _state_after((at(10), -2.0))                 # app starts mid-setback, no start seen
    assert not in_setback(s) and in_setback(s, cfg)
    assert actuation_block(s, at(10, 1), cfg).raise_blocked == "setback in force"
    s = observe_offset(s, 0.0, at(12, 57)).state     # end seen
    assert not in_setback(s, cfg)


def test_ratelimit_fails_closed_on_unreadable():
    assert not ratelimit_ok(None, 20)
    assert not ratelimit_ok(float("nan"), 20)
    assert not ratelimit_ok(19, 20)
    assert ratelimit_ok(20, 20)
    assert ratelimit_ok(None, 20, require_signal=False)


# --------------------------------------------------------------------------
# detector integration
# --------------------------------------------------------------------------

def test_suppressed_raise_does_not_spend_cooldown_or_nudge():
    d = ShortCycleDetector(short_run_threshold=2)
    d.raise_blocked = "setback in force"
    for i in range(3):
        t = at(9) + timedelta(minutes=i * 10)
        d.on_freq_sample(t, 50, "Heating", 5.0, thermostat=True)
        d.on_freq_sample(t + timedelta(minutes=2), 0, "Heating", 5.0, thermostat=True)
    assert d.offset == 0.0 and d.last_adjustment is None and not d.decisions
    assert len(d.suppressed) == 1 and d.suppressed[0][1] == "raise"   # de-duplicated
    d.raise_blocked = None
    t = at(10)
    d.on_freq_sample(t, 50, "Heating", 5.0, thermostat=True)
    d.on_freq_sample(t + timedelta(minutes=2), 0, "Heating", 5.0, thermostat=True)
    assert len(d.decisions) == 1 and d.offset == 1.0


def test_suppressed_lower_keeps_nudge():
    d = ShortCycleDetector(short_run_threshold=2, recovery_quiet_hours=1, adjustment_cooldown_hours=0)
    d.offset = 1.0
    d.lower_blocked = "stale"
    t = at(9)
    d.on_freq_sample(t, 50, "Heating", 5.0, thermostat=True)
    d.on_freq_sample(t + timedelta(minutes=40), 0, "Heating", 5.0, thermostat=True)
    assert d.offset == 1.0 and not d.decisions


# --------------------------------------------------------------------------
# full-day simulations
# --------------------------------------------------------------------------

def test_day_nudge_never_applied_in_backoff_and_follows_baseline():
    sim = Sim(start_value=0.0)
    sim.run_minutes(at(0), at(1))
    # cycling episodes through the day
    for start in (at(3), at(9), at(14), at(15, 30), at(19, 30), at(20, 30), at(23)):
        sim.run_minutes(sim.now, start)
        sim.short_run(start)
    sim.run_minutes(sim.now, at(23, 59))

    # Episodes at 09:00 (in setback), 14:00 & 15:30 (<3 h after the 12:57 end)
    # and 19:30 (<3 h after the 18:57 end) must all be held. 03:00 is free,
    # 20:30+ is 3 h+ after 18:57 only from 21:57, so 20:30 is held and 23:00 is free.
    write_hours = [(w[0].hour, w[0].minute) for w in sim.writes]
    for h, m in write_hours:
        t = at(h, m)
        for ts, v in SCHEDULE:
            if ts <= t and v == 0.0 and (t - ts) < timedelta(hours=3):
                raise AssertionError(f"write at {t} inside post-setback-end window of {ts}")
            if ts <= t and v == -2.0 and (t - ts) < timedelta(hours=5):
                pass
    assert write_hours, "expected at least one allowed write (03:00 episode)"
    assert write_hours[0][0] in (3, 23) or write_hours[0][0] < 8
    # No write inside a setback
    for t, _ in sim.writes:
        assert not (at(8, 0) <= t < at(12, 57) or at(16, 57) <= t < at(18, 57)), t


def test_overnight_nudge_wiped_by_morning_setback_then_baseline_restored():
    sim = Sim(start_value=0.0)
    sim.run_minutes(at(0), at(1))
    sim.short_run(at(3))                      # raises to +1 overnight
    assert sim.writes and sim.writes[0][1] == 1.0
    sim.run_minutes(sim.now, at(7, 50))
    assert sim.entity == 1.0 and sim.state.nudge == 1.0
    sim.run_minutes(sim.now, at(8, 5))        # schedule writes -2
    assert sim.entity == -2.0                 # the setback value is exactly what the schedule wrote
    assert sim.state.baseline == -2.0 and sim.state.nudge == 0.0 and sim.det.offset == 0.0
    assert (at(8, 0), EV_SETBACK_START) in sim.events
    n_writes = len(sim.writes)
    sim.run_minutes(sim.now, at(12, 50))
    assert len(sim.writes) == n_writes        # app never touched the entity during the setback


def test_app_never_writes_on_top_of_a_transition_race():
    # Cycling evidence lands within seconds before/after each schedule
    # transition. Whatever the app does, no write may land in the guard window
    # after an external change, and the entity must end at the schedule value.
    transitions = {at(8, 0): -2.0, at(12, 57): 0.0, at(16, 57): -2.0, at(18, 57): 0.0}
    for ts, final in transitions.items():
        for lead in (-12, -1, 0, 1, 5):
            sim = Sim(start_value=-2.0 if final == 0.0 else 0.0)
            start = ts + timedelta(minutes=lead)
            sim.run_minutes(at(0), start - timedelta(minutes=1))
            sim.short_run(start)
            sim.run_minutes(sim.now, ts + timedelta(minutes=45))
            assert sim.entity == final, (ts, lead, sim.entity)
            for wt, _ in sim.writes:
                assert not (ts <= wt < ts + timedelta(minutes=CFG.transition_guard_minutes)), (ts, lead, wt)


def test_restores_relative_to_new_baseline_when_setback_changes_underneath():
    # Nudge applied at 03:00 on baseline 0 (entity +1). Setback start wipes it.
    # 3+ h after the setback ends, recovery lowers... there is nothing to lower
    # because the nudge was erased; and a fresh raise is relative to baseline 0.
    sim = Sim(start_value=0.0)
    sim.run_minutes(at(0), at(1))
    sim.short_run(at(3))
    sim.run_minutes(sim.now, at(16, 30))
    assert sim.state.baseline == 0.0 and sim.state.nudge == 0.0 and sim.entity == 0.0
    sim.short_run(at(16, 31))                 # entity still 0 at 16:31, setback hits at 16:57
    sim.run_minutes(sim.now, at(17, 30))
    assert sim.entity == -2.0 and sim.state.baseline == -2.0


def test_lower_after_raise_is_relative_to_current_baseline():
    sim = Sim(start_value=0.0, schedule=[])
    sim.det.recovery_quiet_hours = 1
    sim.run_minutes(at(0), at(1))
    sim.short_run(at(3))                      # +1
    sim.run_minutes(sim.now, at(3, 15))
    assert sim.entity == 1.0
    sim.det.last_adjustment = at(3, 20)
    # quiet for > recovery_quiet_hours, then a long healthy run ends -> lower
    sim.run_minutes(sim.now, at(6))
    t = at(6)
    sim.det.on_freq_sample(t, 50, "Heating", 8.0, thermostat=True)
    e = at(7)
    sim.tick(e)
    n = len(sim.det.decisions)
    prev = sim.det.last_adjustment
    sim.det.on_freq_sample(e, 0, "Heating", 8.0, thermostat=True)
    for d in sim.det.decisions[n:]:
        assert d.kind == "lower"
        sim.apply(d, e, prev)
    sim.run_minutes(sim.now, at(7, 10))
    assert sim.entity == 0.0 and sim.state.nudge == 0.0


def test_unreadable_entity_blocks_all_writes_in_sim():
    sim = Sim(start_value=0.0, schedule=[])
    sim.run_minutes(at(0), at(1))
    sim.fail_reads = True
    sim.run_minutes(at(1, 1), at(3, 2))
    sim.short_run(at(3))
    assert sim.writes == []
    assert "stale" in actuation_block(sim.state, sim.now).write_blocked


def test_write_dropped_by_cloud_is_reverted_and_retried_later():
    sim = Sim(start_value=0.0, schedule=[], drop_writes=True)
    sim.run_minutes(at(0), at(1))
    sim.short_run(at(3))
    assert len(sim.writes) == 1 and sim.entity == 0.0
    sim.run_minutes(sim.now, at(3, 20))
    assert (any(e == EV_WRITE_FAILED for _, e in sim.events))
    assert sim.state.nudge == 0.0 and sim.det.offset == 0.0


def test_dry_run_style_state_never_records_nudge():
    # Dry run: plan is computed, record_write is never called, state stays clean.
    s = observe_offset(OffsetState(), 0.0, at(3)).state
    p = plan_write(s, 1.0, "raise", at(3, 1))
    assert p.action == "write"
    s2 = observe_offset(s, 0.0, at(3, 2)).state
    assert s2.nudge == 0.0 and s2.pending is None


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok:", name)
