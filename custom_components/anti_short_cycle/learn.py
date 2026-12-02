"""Outcome learning for the guardian: which flow-temperature offset stops the short cycling, at which
outdoor temperature - learned from what actually happened, then locked.

Pure python (no Home Assistant imports). Life cycle, same words as Heat Pump Foresight:
  learning   collecting exposure (hours) and turndown short runs per (outdoor band, offset)
  converged  every band that has seen action has a best offset backed by enough hours, unchanged lately
  locked     table frozen; short runs since the lock are compared with what the table predicts
  diverged   locked, and short runs far exceed the table's prediction
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

MODE_LEARN = "learn"
MODE_LOCKED = "locked"

BIN_K = 2.0                 # outdoor band width, K
MIN_HOURS = 6.0             # exposure before an offset's rate is trusted
RESOLVED_HOURS = 24.0       # exposure at the best offset before a band counts as settled
CONVERGE_TOTAL_H = 72.0     # total exposure before convergence is considered
STABLE_H = 48.0             # exposure since the last change of any band's best offset
SINCE_RESET_H = 168.0       # locked: compare the last week, then restart the count


def band(outdoor: float) -> int:
    return int(math.floor(outdoor / BIN_K) * BIN_K)


class OutcomeLearner:
    def __init__(self, mode: str = MODE_LEARN, auto_lock: bool = False):
        self.mode = mode
        self.auto_lock = auto_lock
        self.cells: Dict[Tuple[int, float], List[float]] = {}   # (band, offset) -> [hours, shorts]
        self.total_h = 0.0
        self.best: Dict[int, float] = {}                         # band -> best offset
        self.h_since_change = 0.0
        self.locked_rates: Dict[int, float] = {}                # band -> rate/h at lock
        self.since: Dict[int, List[float]] = {}                 # band -> [hours, shorts] since lock
        self.since_h = 0.0
        self.status = "learning"
        self.events: List[dict] = []
        self._announced_converged = False
        self._div = False

    # ----------------------------------------------------------------- inputs
    def tick(self, hours: float, outdoor: Optional[float], offset: float) -> None:
        if outdoor is None or hours <= 0:
            return
        b = band(outdoor)
        if self.mode == MODE_LEARN:
            c = self.cells.setdefault((b, round(offset, 1)), [0.0, 0.0])
            c[0] += hours
            self.total_h += hours
            self.h_since_change += hours
            self._refresh_best()
        else:
            s = self.since.setdefault(b, [0.0, 0.0])
            s[0] += hours
            self.since_h += hours
            if self.since_h >= SINCE_RESET_H:
                self.since, self.since_h = {}, 0.0
        self._evaluate()

    def short(self, outdoor: Optional[float], offset: float) -> None:
        """A turndown-driven short run just ended."""
        if outdoor is None:
            return
        b = band(outdoor)
        if self.mode == MODE_LEARN:
            self.cells.setdefault((b, round(offset, 1)), [0.0, 0.0])[1] += 1
            self._refresh_best()
        else:
            self.since.setdefault(b, [0.0, 0.0])[1] += 1
        self._evaluate()

    # ---------------------------------------------------------------- analysis
    def rate(self, b: int, offset: float) -> Optional[float]:
        c = self.cells.get((b, round(offset, 1)))
        if not c or c[0] < MIN_HOURS:
            return None
        return c[1] / c[0]

    def _refresh_best(self) -> None:
        bands = {b for b, _ in self.cells}
        for b in bands:
            cand = [(self.rate(b, o), o) for (bb, o) in self.cells if bb == b]
            cand = [(r, o) for r, o in cand if r is not None]
            if not cand:
                continue
            new = min(cand, key=lambda t: (round(t[0], 4), t[1]))[1]
            if self.best.get(b) != new:
                if b in self.best:
                    self.h_since_change = 0.0
                self.best[b] = new

    def _active(self) -> List[int]:
        out = []
        for b in {b for b, _ in self.cells}:
            h = sum(c[0] for (bb, _), c in self.cells.items() if bb == b)
            s = sum(c[1] for (bb, _), c in self.cells.items() if bb == b)
            if s >= 1 or h >= 12:
                out.append(b)
        return out

    def _resolved(self, b: int) -> bool:
        o = self.best.get(b)
        c = self.cells.get((b, o)) if o is not None else None
        return bool(c and c[0] >= RESOLVED_HOURS)

    def _evaluate(self) -> None:
        prev = self.status
        if self.mode == MODE_LOCKED:
            exp = sum(h * self.locked_rates.get(b, 0.0) for b, (h, _s) in self.since.items())
            got = sum(s for _h, s in self.since.values())
            if not self._div and got >= 4 and got > 2.0 * exp + 3.0:
                self._div = True
            elif self._div and got <= 1.5 * exp + 2.0:
                self._div = False
            self.status = "diverged" if self._div else "locked"
        else:
            self.status = "learning"
            act = self._active()
            if (self.total_h >= CONVERGE_TOTAL_H and act and all(self._resolved(b) for b in act)
                    and self.h_since_change >= STABLE_H):
                self.status = "converged"
                if self.auto_lock:
                    self.lock()
        if self.status == "converged" and not self._announced_converged:
            self._announced_converged = True
            self.events.append({"kind": "converged", "bands": len(self._active()), "hours": round(self.total_h)})
        elif self.status != prev and self.status in ("diverged", "locked") and prev != "locked" or \
                (self.status == "diverged" and prev != "diverged"):
            self.events.append({"kind": self.status, "bands": len(self.best), "hours": round(self.total_h)})

    # ------------------------------------------------------------ mode control
    def lock(self) -> None:
        if self.mode == MODE_LOCKED:
            return
        self.mode = MODE_LOCKED
        self.locked_rates = {}
        for b, o in self.best.items():
            r = self.rate(b, o)
            self.locked_rates[b] = r if r is not None else 0.0
        self.since, self.since_h, self._div = {}, 0.0, False
        self.status = "locked"
        self.events.append({"kind": "locked", "bands": len(self.best), "hours": round(self.total_h)})

    def unlock(self) -> None:
        self.mode = MODE_LEARN
        self.since, self.since_h, self._div = {}, 0.0, False
        self._announced_converged = False
        self.status = "learning"

    def reset(self) -> None:
        self.__init__(auto_lock=self.auto_lock)

    def pop_events(self) -> List[dict]:
        ev, self.events = self.events, []
        return ev

    # -------------------------------------------------------------- reporting
    def suggest(self, outdoor: Optional[float]) -> Optional[float]:
        if outdoor is None:
            return None
        return self.best.get(band(outdoor))

    def table(self) -> Dict[str, dict]:
        out = {}
        for b in sorted({b for b, _ in self.cells}):
            offs = {str(o): {"hours": round(c[0], 1), "shorts": int(c[1])}
                    for (bb, o), c in sorted(self.cells.items()) if bb == b}
            out[f"{b}..{b + int(BIN_K)}C"] = {"best_offset_c": self.best.get(b), "offsets": offs}
        return out

    def summary(self, outdoor: Optional[float] = None) -> dict:
        return {"mode": self.mode, "status": self.status, "exposure_hours": round(self.total_h, 1),
                "bands_learned": len(self.best), "learned_offset_c": self.suggest(outdoor),
                "auto_lock": self.auto_lock, "table": self.table()}

    # ------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        return {"mode": self.mode, "auto_lock": self.auto_lock,
                "cells": [[b, o, c[0], c[1]] for (b, o), c in self.cells.items()],
                "total_h": self.total_h, "best": {str(k): v for k, v in self.best.items()},
                "h_since_change": self.h_since_change,
                "locked_rates": {str(k): v for k, v in self.locked_rates.items()},
                "since": {str(k): v for k, v in self.since.items()}, "since_h": self.since_h,
                "div": self._div, "announced": self._announced_converged}

    def load_dict(self, d: dict) -> None:
        try:
            self.mode = d.get("mode", MODE_LEARN)
            if self.mode not in (MODE_LEARN, MODE_LOCKED):
                self.mode = MODE_LEARN
            self.cells = {(int(b), float(o)): [float(h), float(s)] for b, o, h, s in d.get("cells", [])}
            self.total_h = float(d.get("total_h", 0.0))
            self.best = {int(k): float(v) for k, v in d.get("best", {}).items()}
            self.h_since_change = float(d.get("h_since_change", 0.0))
            self.locked_rates = {int(k): float(v) for k, v in d.get("locked_rates", {}).items()}
            self.since = {int(k): [float(a) for a in v] for k, v in d.get("since", {}).items()}
            self.since_h = float(d.get("since_h", 0.0))
            self._div = bool(d.get("div", False))
            self._announced_converged = bool(d.get("announced", False))
            self._evaluate()
            self.events = []
        except (KeyError, TypeError, ValueError, AttributeError):
            self.reset()
