# The reference house: measured thermal model

> **Caveat before any number below is used.** `UA`, and therefore `C` and the
> oversize factor, are derived from the unit's own heat meter, which is
> computed from ESPAltherma flow-rate and ΔT registers and has **not** been
> independently verified — see [REVIEW.md](../REVIEW.md) finding 15. The time
> constant `τ` and all run-length/cycling statistics do not depend on it and
> are unaffected.

Everything here is measured from the reference installation's own emoncms
history (45 days, 2026-10-16 → 2026-11-30, 5-minute resolution), not taken
from a design document. It exists because the anti-cycling algorithm's whole
case rests on claims about *why* this heat pump stops, and those claims are
only checkable against a model of the building it is heating.

Scripts: `tests/replay.py` for the detector backtest; the thermal-model
analysis is reproduced by the emoncms feed IDs listed in
[evidence.md](evidence.md).

## Parameters

| Parameter | Measured value | How |
|---|---|---|
| **Heat loss coefficient (UA)** | **97 W/K** | Origin-constrained fit of daily space-heating kWh against mean (T_room − T_outdoor), restricted to the 14 days whose room temperature returned to within ±0.6 K of its start value |
| **Time constant (τ)** | **67 h** | Newton-cooling fit, `dT_in/dt = −(1/τ)(T_in − T_out)`, over 47 compressor-off no-DHW segments ≥45 min |
| **Effective thermal capacity (C)** | **6.5 kWh/K** | C = τ·UA |
| **Free-running cooling rate** | **0.14–0.24 K/h** at 8–16 K indoor-outdoor difference | binned means, same segments |
| **Design heat loss** | **2.33 kW** at −3 °C outdoor / 21 °C indoor | UA × 24 K |
| **Installed capacity** | 6.0 kW (Altherma EBLA06E3V3) | nameplate |
| **Oversize factor** | **2.6×** | 6.0 / 2.33 |

The τ fit is the weakest number here: R² = 0.118 on the unconstrained version,
because free-running segments are contaminated by solar and occupancy gains
(of 121 qualifying off-segments, 74 were *warming*, not cooling, and were
excluded). The origin-constrained and unconstrained fits agree closely (67 h
vs 63 h at a 10 K driving difference), which is the main reason to believe the
magnitude. Treat it as "60–70 h", not 67.0.

## What this means for short cycling

**The oversize factor is the root cause, and this app does not address it.**
A 6 kW unit on a 2.33 kW design load spends essentially the whole heating
season below its minimum modulated output. Measured minimum sustained
electrical draw is ~250–400 W; at a COP around 5.5 that is ~1.4–2.2 kW of
heat, which is already 60–95% of the *design-day* load and far above a mild-day
load. At 12 °C outdoor the house needs roughly 97 × 9 = 0.9 kW, well under
half of what the compressor can deliver at minimum.

So the unit cannot avoid cycling at mild outdoor temperatures by modulating,
and the measured run-length distribution follows exactly that:

| Outdoor | Space-heating runs | Short (≤5 min) | Median run |
|---|---|---|---|
| 2–5 °C | 57 | 29.8% | 25 min |
| 5–8 °C | 34 | 2.9% | 95 min |
| 8–11 °C | 223 | 32.3% | 25 min |
| 11–14 °C | 149 | 45.0% | 10 min |
| 14–20 °C | 37 | 70.3% | 5 min |

(150 W on-threshold, DHW runs excluded. The 5–8 °C row is the anomaly and is
probably a small-sample artefact — 34 runs, and the band coincides with a
period when the outdoor-temperature feed was intermittently frozen.)

Raising the curve shifts *where* on this table the house sits — it cannot
change the fact that minimum output exceeds mild-weather load. That bounds how
much this app can ever achieve, and it is an argument that the real fixes are
volume (a buffer) or hardware, not control. The app's honest claim is that it
reduces cycling in the 8–16 °C band, not that it solves the problem.

## Is the setback earning its keep?

The reference installation runs an Onecta schedule that steps the
leaving-water offset down and back up ~4×/day. This is a deliberate setback,
configured by the owner — not a rogue writer (see [REVIEW.md](../REVIEW.md)
finding 2c). The question is whether it pays, because retiring it is one of
the options for letting this app own its actuator.

Measured over 31 setback events with live room and outdoor feeds:

| | Median |
|---|---|
| Setback held | 5.0 h |
| Room droop | **0.82 K** (0.177 K/h) |
| Recovery heat | 8.04 kWh |
| COP during recovery | 5.50 |
| COP same day outside recovery | 5.73 |
| **Paired COP penalty** | **−0.20 (−3.5%)**, n=31 |

Energy balance per event: a 0.82 K droop over 5 h is a ~0.41 K reduction in
mean indoor temperature, so the heat *not* lost is 97 W/K × 0.41 K × 5 h ≈
**0.20 kWh thermal**, or about 0.035 kWh of electricity at the prevailing COP.
The recovery COP penalty on 8 kWh of recovery heat costs about **0.058 kWh**.

**Net: ≈ +0.02 kWh of electricity per setback event — the setback costs
marginally more than it saves.** At roughly two events a day that is on the
order of 15–20 kWh/year, which is inside the noise of this measurement. The
correct conclusion is **not** "the setback is bad"; it is **"the setback is
energy-neutral"**, and that is exactly what a 67-hour time constant predicts:
the house cannot cool fast enough for a 5-hour setback to save anything worth
having.

Two caveats on that arithmetic. The recovery window is capped at 8 h, and many
events hit the cap without the room fully regaining its pre-setback
temperature, so "recovery heat" includes ordinary heating and the COP penalty
is an upper bound. And the paired COP comparison is same-day but not
same-outdoor-temperature.

### The surprise: setback recovery cycles *less*, not more

| Period | Runs | Short (≤5 min) | Median run |
|---|---|---|---|
| First 3 h after a setpoint step-up | 243 | **33.3%** | 25 min |
| All other times | 209 | **48.8%** | 10 min |

Recovery from a setback is the *healthiest* running this heat pump does. The
reason is straightforward once the oversize factor is in view: a thermal
deficit is the only thing on this house that reliably creates enough demand to
keep a 6 kW compressor above its turndown floor. The setback manufactures the
load the unit needs in order to modulate properly.

This inverts the recommendation. Flattening the Onecta schedule so the app can
own the offset outright would remove the single most effective anti-cycling
mechanism currently operating on this system, in exchange for an algorithm
whose benefit is still unproven. **Options 1 and 2 in finding 2c — work
*with* the schedule — are now clearly preferred over option 3.**

It also raises a question this project has not asked: if a deliberate thermal
deficit is what keeps the compressor modulating, a *deeper and less frequent*
setback may beat curve-nudging as an anti-cycling strategy, at no efficiency
cost. That is untested and is not what this app does.
