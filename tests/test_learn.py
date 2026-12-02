import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "anti_short_cycle"))
from learn import OutcomeLearner, band  # noqa: E402


def feed(L, hours, outdoor, offset, shorts):
    """Spread `shorts` over `hours` of exposure."""
    for i in range(int(hours)):
        L.tick(1.0, outdoor, offset)
        if i < shorts:
            L.short(outdoor, offset)


def test_best_offset_is_the_one_with_fewer_shorts():
    L = OutcomeLearner()
    feed(L, 30, 9.0, 0.0, 20)      # lots of cycling at offset 0
    feed(L, 30, 9.0, 1.0, 3)       # far fewer at +1
    feed(L, 30, 9.0, 2.0, 2)
    assert L.suggest(9.5) == 2.0
    assert band(9.0) == 8 and band(-0.5) == -2


def test_converges_locks_then_diverges_and_notifies():
    L = OutcomeLearner()
    feed(L, 40, 9.0, 0.0, 20)
    feed(L, 40, 9.0, 1.0, 2)
    feed(L, 60, 9.0, 1.0, 1)
    assert L.status == "converged"
    assert any(e["kind"] == "converged" for e in L.pop_events())
    L.lock()
    assert L.status == "locked" and L.pop_events()[0]["kind"] == "locked"
    table = L.to_dict()
    feed(L, 20, 9.0, 1.0, 0)
    assert L.status == "locked" and not L.pop_events()
    feed(L, 20, 9.0, 1.0, 15)      # the house changed: cycling is back
    assert L.status == "diverged"
    assert [e["kind"] for e in L.pop_events()] == ["diverged"]
    assert L.to_dict()["cells"] == table["cells"], "locked table must not change"
    assert L.suggest(9.0) == 1.0


def test_auto_lock_unlock_and_roundtrip():
    L = OutcomeLearner(auto_lock=True)
    feed(L, 40, 9.0, 0.0, 20)
    feed(L, 100, 9.0, 1.0, 1)
    assert L.mode == "locked"
    L2 = OutcomeLearner()
    L2.load_dict(json.loads(json.dumps(L.to_dict())))
    assert L2.mode == "locked" and L2.best == L.best and not L2.events
    L2.load_dict({"cells": "junk"})
    assert L2.total_h == 0 and L2.mode == "learn"
    L.unlock()
    assert L.mode == "learn" and L.status == "learning"


def test_quiet_house_with_no_cycling_still_converges_on_zero_offset():
    L = OutcomeLearner()
    feed(L, 100, 12.0, 0.0, 0)
    assert L.status == "converged" and L.suggest(12.0) == 0.0
