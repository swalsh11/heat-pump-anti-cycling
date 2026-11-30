# Critical review

A deliberately adversarial read of this project against the reference
installation (Daikin Altherma EBLA06E3V3 + ESPAltherma + Onecta + a Madoka
room controller). Written to find holes, not to validate. Findings are
ordered by severity. Each is marked **CONFIRMED** (verified against the live
system or the code), or **UNVERIFIED** (a reasoned concern that still needs a
measurement).

---

## 1. The control topology may invalidate the core premise — CONFIRMED

The whole app rests on the ΔT-starvation mechanism: *demand falls below the
compressor's minimum modulated output → the unit can't turn down → it stops →
short cycle. Raise flow temp, raise the required lift, escape the floor.*

That mechanism assumes the **unit's own LWT/ΔT logic** is what stops the
compressor. On the reference system it is not:

```
sensor.altherma_climatecontrol_control_mode   = roomTemperature
sensor.altherma_climatecontrol_setpoint_mode  = weatherDependent
```

`control_mode = roomTemperature` means the **room thermostat (Madoka) holds
start/stop authority**. The weather-dependent curve only decides *how hot* the
water is once the thermostat calls — it does not decide *whether* the unit
runs. Confirmed live: with room 20.2°C against a 19°C setpoint,
`Thermostat ON/OFF = OFF` and `Demand Signal = OFF` while the WD curve was
still happily computing `LW setpoint (main) = 30.7`.

There are therefore **two distinct shutdown causes**, and the app cannot tell
them apart:

| Cause | What stops the compressor | Does raising the offset help? |
|---|---|---|
| **Thermostat satisfied** | Madoka opens the demand signal — room reached target | **No — it makes it worse.** Hotter water heats the room faster, it hits target sooner, and the *on-period gets shorter* |
| **ΔT starvation / turndown floor** | Unit's own controller sees load met at minimum output | Yes — this is the case the app is designed for |

In a thermostat-driven regime, run length ≈ (hysteresis band × thermal mass) /
(heat input − heat loss). Raising flow temp raises heat input, which
**shortens** the on-period. The app counts short on-periods, so it would see
its own intervention make the metric worse, and raise again. That is a
runaway failure mode — and it is consistent with the backtest result where the
offset marches to the +5°C ceiling in five days and never recovers.

Both signals needed to separate the two cases are already on the same
ESPAltherma entity the app polls (`Thermostat ON/OFF`, `Demand Signal`) and
are **not used**.

**This is the finding that matters most.** Until runs are classified by
termination cause, there is no evidence the app's premise applies to this
house at all.

## 2. ~~A cheaper, better lever is being ignored~~ — RETRACTED

> **This finding was wrong and is retracted.** It originally claimed the system
> was overpumping (register `Target delta T heating` reads 10 against a measured
> ΔT of 5.2) and that slowing the pump would be a free fix. Both legs fail. Kept
> here rather than deleted, because the reason it fails is itself worth knowing.

**Leg 1 — the premise was false.** The unit's actual configured target is
**ΔT5**, not ΔT10. Measured ΔT on the verified healthy run was 5.2°C ± 0.6
over 285 minutes, i.e. the system is hitting its target essentially exactly.
There is no overpumping to correct. The `Target delta T heating = 10` register
is mislabelled or reporting a different parameter (see finding 2b).

**Leg 2 — even with headroom, the lever isn't free.** Radiator output is driven
by *mean* water temperature, MWT = (flow + return) / 2 — which is the basis
this project's own sizing calc uses (`mean(Flow, Return) − Design Room Temp`).
To widen ΔT while delivering the same heat, MWT must stay put, so flow rises by
half the ΔT increase and return falls by the same:

```
ΔT5:   flow 35.0  return 30.0   MWT 32.5
ΔT10:  flow 37.5  return 27.5   MWT 32.5   <- same output, flow temp +2.5 K
```

The compressor sees **flow temperature**, not MWT. So widening ΔT5→ΔT10 costs
~2.5 K of lift ≈ **~6% COP** at the project's own 2.5%/K rule — the same
currency the offset-raising approach spends, just reached by a different route.
The pump saving (square law) is real but an order of magnitude smaller:
circulator power is a few tens of watts against a compressor drawing hundreds.

Net: widening ΔT is not a cheaper lever here, it is the same trade wearing a
different hat.

## 2b. Register labels from ESPAltherma are not trustworthy — CONFIRMED

Finding 2 was only ever written because a register said something false, which
makes this the more durable lesson:

| Register | Reads | Reality |
|---|---|---|
| `Target delta T heating` | `10` | actual configured target is **5** |
| `Water pump signal` | `100` | read `100` while `Pump Output = OFF` and `Flow sensor = 0 l/min`, so it is not a live speed percentage |

This is a known ESPAltherma hazard — the `def/ALTHERMA(...).h` label definitions
vary by model and some labels are ambiguous or wrong for a given unit. This same
session hit it twice more: `Indoor ambient temp (R1T)` and `Outlet PHE(R1T)`
both carry the R1T tag while reporting different things (20.2 vs 25.2), and the
`INV primary current`-based COP formula returned a physically impossible COP of
33 because that register captures only part of the system draw.

**This matters directly for the app**, which reads
`INV frequency 1 (rps)` and `I/U operation mode` from this same entity and
treats them as ground truth. Those two have been sanity-checked against
observed behaviour and look right — but nothing else from this entity should be
trusted without cross-checking against an independent source (emoncms CT clamp,
the Onecta-side sensors, or the unit's own installer menu).

## 2c. The app does not own its own actuator — CONFIRMED, SEVERE

The Onecta schedule (`select.altherma_climatecontrol_schedule = "User defined 1"`)
**actively writes the leaving-water offset on a timetable.** From 24 h of
`climate.altherma_leaving_water_offset` history on the reference system:

```
08:00  offset -> -2
12:57  offset ->  0
16:57  offset -> -2
18:57  offset ->  0
07:54  offset -> -2     (next morning)
```

(The 00:06 and 00:15 entries in that history are this review's own manual
actuator tests, not the schedule.)

So the entity the app treats as its private control surface is already owned
and driven by a schedule, roughly four times a day. Consequences:

- **Any adjustment the app makes is wiped within hours** by the next scheduled
  transition. A +1 K nudge applied at 09:00 is gone at 12:57. The app's
  24 h cooldown is *longer than the interval between overwrites*, so in the
  current configuration it can essentially never hold an adjustment long
  enough to matter.
- The two writers fight. Neither is aware of the other.
- This also explains the live observation that triggered finding 7: the app
  restarted at 07:59 reporting `starting offset=-2.0C`, a value it cannot
  itself produce (its floor is 0.0 and it only raises).

**This has to be resolved before the app can work at all**, and it is a design
question, not a bug fix. Options, roughly in order of preference:

1. Move the app's adjustment to a control surface the schedule does not
   touch, if one exists.
2. Have the app read the schedule's current baseline and apply its offset
   *relative* to it, re-applying after each transition.
3. Retire the schedule's offset entries and let the app own the value
   outright - simplest, but gives up whatever the schedule was achieving.

Until one of these is chosen, measured results from the live app will be
confounded by schedule transitions.

## 3. Backtest and live detector use different input signals — CONFIRMED

The README claims the backtest "replays the exact same `core.ShortCycleDetector`
logic." That is true of the *decision* logic and false of the *detector input*:

- Live: `INV frequency 1 (rps) > 0`
- Backtest (`tests/replay.py`): `total_electric_Power > 500 W`

These segment runs very differently. Measured on this house, sustained
minimum-modulation running draws **~250-300 W total** — *below* the backtest's
500 W threshold. The backtest therefore reads genuine low-modulation running
as "off" and manufactures phantom short cycles the live detector would never
see. (The separate minimum-modulation analysis had to drop the threshold to
150 W to find real floor-holding runs at all.)

Consequence: **the headline backtest result — "pegs at +5°C within five
days" — is probably inflated**, and may be partly an artifact of threshold
choice rather than real cycling. It needs re-running at a 150 W threshold
before any conclusion is drawn from it.

## 4. Defrost is not handled — CONFIRMED (code), but LOW IMPACT

A defrost stops and restarts the compressor, which to this detector is
indistinguishable from a short cycle. `Defrost Operation` is exposed on the
same entity already polled and was unused.

**An earlier draft of this finding overstated it**, claiming defrosts would
contaminate "exactly the outdoor temperatures where the app is most likely to
act." That is wrong. The outdoor coil runs roughly 5-10 K below ambient, so at
the 8-16°C where this house actually cycles the coil is comfortably above
freezing and cannot frost. Worst frosting is the mild-damp **0-7°C** band
(below about -5°C the air carries too little moisture for rapid frosting) —
which in Ireland is common, but is *not* where the app operates.

The measured data agrees: short-run share at 0-4°C is the **lowest** of any
band (29-43%, against 70-81% at 8-16°C). If defrost were injecting large
numbers of phantom short runs at the cold end, that figure would be inflated,
and it is not. There is an unexplained step up at 5-7°C (54-62%) where frosting
starts to become possible, so some contamination there cannot be ruled out —
emoncms carries no defrost feed, so it cannot be checked historically.

Handling it is nearly free regardless, so it has been **fixed** alongside
finding 5 rather than left open.

## 5. DHW exclusion is sampled only at run start — CONFIRMED (code)

`current_run_mode` is captured when the compressor starts and never
re-checked. A space-heating run interrupted mid-run by a DHW call (3-way valve
diverts) is still classified as space heating, and its artificially truncated
duration counts as a short cycle. Given how often DHW runs on this system,
this will produce false positives.

## 6. An AppDaemon restart silently bypasses the 24h cooldown — CONFIRMED (code)

`initialize()` resets `last_adjustment = None`, and `_evaluate` treats
`last_adjustment is None` as "cooldown elapsed." So **every restart clears the
safety interlock**. Restarts happen on every config edit, add-on update, and
HA host reboot — this session alone triggered roughly eight. During a
cycling-heavy period with a few restarts, the app could raise far more often
than its stated once-per-24h bound. The rolling window and decision history
are lost at the same time.

## 7. The app's idea of the current offset goes stale — CONFIRMED (code)

`self.detector.offset` is read from the entity **once**, in `initialize()`.
Thereafter it is only ever updated internally by the app's own decisions.
Anything else that moves the offset — the Onecta schedule
(`select.altherma_climatecontrol_schedule = "User defined 1"` is active), the
Daikin app, a human, this session's own manual tests — desynchronises the
app's model from reality. It will then compute `target = stale_offset + step`,
which may not be the intended absolute value. `_sync_config_from_ha()` syncs
tunables but pointedly **not** the offset itself.

## 8. Open loop wearing a closed-loop costume — CONFIRMED (code)

Nothing measures whether an adjustment *worked*. There is no "the last +1°C
didn't reduce the short-run rate, so stop raising" logic. The app will march
to its ceiling whether or not the intervention is helping — which, per
finding 1, it may not be.

## 9. `short_run_minutes = 5` contradicts the project's own cited evidence — CONFIRMED

The benchmark section cites EA Technology/DECC recommending a **≥6 minute**
minimum run time. The detector classifies ≤5 min as short. Runs of 5-6
minutes — which that study treats as harmful — are counted as healthy.

## 10. The COP comparison overclaims — CONFIRMED

The README states the ~2× COP gap "doesn't depend on" the assumed constant
10 L/min flow rate. That is not defensible: flow rate modulates with pump
speed, and pump duty differs between a steady run and a cycling episode. The
assumption biases the comparison by an unknown amount *in an unknown
direction*. The shape of the trace is real; the ratio is not established.

## 11. The cost/benefit arithmetic has never been closed — UNVERIFIED

Raising the offset +5°C costs roughly **12.5%** COP at the project's own cited
2.5%/K. The benefit — avoided cycling losses — has never been measured on
*this* unit. The ~40% cycling penalty is modelled; the EA Technology
measurement that corroborates it is on **fixed-speed** compressors, a harsher
failure mode than an inverter unit. If the real penalty here is closer to
Sakellari's 1-2% for inverter ASHPs, **+5°C is a net loss of ~10%**.

The app is currently live, with `dry_run: false`, writing to a real heat pump,
on a premise that has not been validated on this machine.

## 12. Minor

- `min_offset_c` / `max_offset_c` are read live from sliders with no
  `min < max` validation.
- `short_run_threshold` is cast from a float `input_number` with no bounds check.
- The Onecta rate-limit sensor does not decrement per write (verified: stayed
  at 90 across a write), so it is a stale budget estimate, not a live counter —
  `ratelimit_floor` is a weaker guard than it appears.

---

## What *is* verified and solid

Credit where due — the following were tested and work:

- **The actuator chain, end to end.** Writing `climate.altherma_leaving_water_offset`
  = +3.0 moved `LW setpoint (main)` 30.7 → 33.7 (exactly +3.0 K, ~20 s latency),
  and reverting restored 30.7. HA → Onecta cloud → indoor unit → WD curve shift
  is confirmed working.
- **The ΔT measurements.** Healthy run ΔT 5.2°C ± 0.6 over 285 min vs 2.4°C
  while cycling, collapsing to ~0.5°C at each shutoff, both windows verified
  single-regime. That is real, well-sourced data.
- **The temperature-band and room-gap correlations.** 70-81% short-run share at
  8-16°C outdoor vs 30-40% below 5°C; ~50% at/below setpoint rising to ~75-85%
  at 2°C+ above. Both drawn from 13 months of this house's own data.
- **Safety bounds, dry-run default, and the live-config plumbing** all behave as
  documented.

## Recommended order of work

1. **Stop raising until termination cause is classified** (finding 1). Add
   `Thermostat ON/OFF` / `Demand Signal` / `Defrost Operation` to the run
   record and only count turndown-driven stops. Until then, consider returning
   to `dry_run: true`.
2. **Run the QA experiment** in `tests/qa_curve_response.py` — it tests the
   causal claim in both directions on the real machine.
3. **Re-run the backtest at a 150 W threshold** (finding 3) and see whether the
   ceiling-pegging result survives.
4. **Fix the restart amnesia and the stale-offset read** (findings 6, 7) — both
   are small, contained code changes.
5. **Cross-check any ESPAltherma register before relying on it** (finding 2b).
   The two the app depends on look right, but the entity has already produced
   three demonstrably wrong readings in one session.

Note that there is **no cheap lever waiting to be found here** — widening ΔT
was the obvious candidate and it costs the same ~2.5%/K in flow temperature
that raising the offset does (finding 2). If cycling on this house turns out to
be thermostat-driven (finding 1), the fix is more likely to be in Madoka's
hysteresis/setback behaviour than anywhere this app can currently reach.
