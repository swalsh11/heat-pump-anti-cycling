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

## 2. A cheaper, better lever is being ignored — CONFIRMED

Live readings:

```
Target delta T heating = 10      (the unit is configured for ΔT10)
Water pump signal      = 100     (pump at 100%)
measured ΔT            = 5.2°C on a healthy run, 2.4°C while cycling
```

The unit wants ΔT10 and is getting ΔT5 — the circulator is moving roughly
twice the flow the configured ΔT implies. This skill's own design reference is
explicit that *a lower system ΔT narrows the gap to the compressor's minimum
turndown, raising short-cycle risk*. So overpumping is itself a cycling
contributor here.

Reducing pump speed would raise ΔT toward target, cut flow rate, and reduce
cycling — and by the pump square law (also documented in the design skill:
double the flow → 8× the pump power) it would **save** energy rather than
costing the ~2.5%/K that raising flow temp costs.

The project reached for the expensive lever and never evaluated the free one.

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

## 4. Defrost is not handled — CONFIRMED (code)

A defrost stops and restarts the compressor. To this detector that is
indistinguishable from a short cycle. `Defrost Operation` is exposed on the
same entity already polled and is unused. In damp Irish weather at 2-7°C,
defrosts every 40-60 min would inject a steady stream of false short runs —
at exactly the outdoor temperatures where the app is most likely to act.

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
5. **Evaluate pump speed** as the primary lever (finding 2) before spending
   flow temperature on the problem.
