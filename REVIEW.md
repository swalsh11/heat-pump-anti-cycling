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
ESPAltherma entity the app polls (`Thermostat ON/OFF`, `Demand Signal`).

**This is the finding that matters most.** Until runs are classified by
termination cause, there is no evidence the app's premise applies to this
house at all.

> **Code fixed 2026-11-30, field validation still outstanding.**
> `core.ShortCycleDetector` now latches the thermostat/demand signal on every
> sample and classifies each stop as `turndown`, `thermostat` or `unknown`.
> Only `turndown` stops count toward the threshold, and `unknown` *fails
> closed* — no signal means no action, because acting on an unclassified stop
> is precisely the runaway above. `require_turndown_cause: false` opts out for
> installations where the unit's own LWT logic holds start/stop authority and
> there is no thermostat to read. The status sensor now exposes
> `short_runs_actionable` alongside `short_runs_all` and a `stop_causes`
> breakdown, so the share of cycling this app *cannot* fix is visible rather
> than assumed. What this does **not** yet establish is the real-world split
> between the two causes on this house — that still needs a cold-day QA run
> (see "Live QA, 2026-11-30" below).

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

## 2c. The app does not own its own actuator — CONFIRMED, SEVERE; coexistence IMPLEMENTED, UNTESTED ON HARDWARE

> **Reframed 2026-11-30.** The owner confirmed this schedule is deliberate: it
> is their own setback, configured in the Onecta app. So the *behaviour* is
> correct and there is no misconfiguration to fix — the conflict is purely
> architectural, two intentional writers on one entity. The resolution options
> below stand, but their ranking has changed now that the setback has been
> measured (see the end of this finding).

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

**Ranking, after measuring the setback (2026-11-30).** Option 3 looked
cheapest until the schedule was analysed, and is now the worst of the three.
Over 31 setback events: the setback is **energy-neutral** (≈ +0.02 kWh
electricity per event — it costs marginally more than it saves, well inside
the noise), but the first three hours after a setback ends is the **least**
cycling-prone running this heat pump does — 33.3% short runs vs 48.8% at all
other times, median run 25 min vs 10 min. The thermal deficit a setback
creates is the only thing on this house that reliably generates enough demand
to hold a 2.6×-oversized compressor above its turndown floor. Retiring the
schedule would therefore delete the most effective anti-cycling mechanism
currently operating, in exchange for an algorithm whose benefit is unproven.
**Prefer options 1 and 2 — work with the schedule.** Full numbers and method
in [docs/house-model.md](docs/house-model.md).

### Status 2026-11-30 (branch `setback-coexistence`): option 2 implemented

Implemented in `apps/anti_short_cycle/core.py` as pure functions, wired into
`anti_short_cycle.py`, default on (`coexist_with_setback`), `dry_run` still true:

- The entity is modelled as **baseline (the schedule's) + nudge (ours)**.
  `observe_offset` treats any reading that is not `baseline + nudge` as an
  external write: the baseline is replaced and the nudge dropped, because the
  schedule writes absolutes and has erased it. A drop of >= 0.5 K is a setback
  start, a rise a setback end.
- `plan_write` computes every write as `baseline + nudge` from the latest read
  (the app also re-reads immediately before writing), clamped to absolute
  bounds. This resolves finding 7 for this mode as well.
- `actuation_block`: no writes for 10 min after any external change; no
  raises during the setback, 30 min after it starts, or 3 h after it ends
  (the least cycling-prone period); lowers are still allowed outside the guard.
  A held decision does not spend the adjustment cooldown.
- Fails closed on an unreadable/stale offset (10 min), a write still in
  flight, and (new) an unreadable Onecta rate-limit sensor.
- `tests/test_setback_coexistence.py` simulates the measured 4-transition day,
  exact races between a cycling episode and a transition, dropped writes, and
  unreadable reads.

**Not verified, and what the tests cannot tell us:**

- The simulation encodes my *assumption* that the Onecta schedule writes
  absolute values and wipes the nudge. The 24 h history is consistent with it
  but it has never been tested by actually applying a nudge across a real
  transition. If Onecta instead only writes on change, or the cloud applies a
  stale value later, the transition guard may be too short.
- Setback detection is from the entity value only; a manual change is
  indistinguishable and gets the same backoff. If the app starts mid-setback it
  cannot know (set `setback_below_c` to cover this).
- A nudge applied before an AppDaemon restart is indistinguishable from the
  baseline afterwards and would be adopted as such (finding 6 territory).
- Consequence of the default windows: with this schedule raises are possible
  essentially only overnight (~22:00-07:30), so the app will be mostly inert.
  Whether that is the right trade is exactly finding 14's question; the 3 h
  post-setback figure comes from 31 events on one house.
- Untested on hardware or live in AppDaemon (the wiring in
  `anti_short_cycle.py` is syntax-checked only; the pure logic has the tests).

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

Consequence: the short-run *counts* this backtest reports are not trustworthy
in absolute terms.

> **Measured 2026-11-30 — and the conclusion is half right.** `replay.py`
> gained a `--sweep` mode that replays one fetch at several thresholds. Over
> 2026-11-14 → 11-24:
>
> | on-threshold | runs | short | short % | decisions | final offset |
> |---|---|---|---|---|---|
> | 100 W | 273 | 139 | 50.9% | 5 | +5.0 °C |
> | 150 W | 272 | 138 | 50.7% | 5 | +5.0 °C |
> | 200 W | 271 | 137 | 50.6% | 5 | +5.0 °C |
> | 300 W | 579 | 410 | 70.8% | 5 | +5.0 °C |
> | 500 W | 1015 | 908 | 89.5% | 5 | +5.0 °C |
>
> **The count claim is confirmed and is worse than stated**: at 500 W the
> backtest sees 908 short runs where a 150 W threshold sees 138, and the short
> share inflates from 51% to 90%. Anything quantitative taken from the old
> 500 W default is void. The default is now 150 W.
>
> **The "pegs at +5 °C" claim is NOT a threshold artifact, and the earlier
> suspicion that it was is withdrawn.** The offset reaches the ceiling in five
> raises at *every* threshold from 100 W to 500 W. The runaway is therefore
> caused by the missing stop-cause classification (finding 1) and nothing else
> — exactly as finding 1 predicts, since with classification disabled every
> stop counts, including the thermostat-driven ones that raising the curve
> makes worse. `replay.py` must disable `require_turndown_cause` to run at all,
> because emoncms carries no thermostat signal; its output is now labelled as
> an upper bound on live behaviour rather than a prediction of it.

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

## 13. Post-DHW recovery runs are counted as cycling — CONFIRMED, FIXED

Found by inspecting a single day's samples (2026-11-30) rather than by reading
the code, which is why the earlier mid-run DHW fix missed it.

That day had exactly four runs the detector would have called short cycles:
04:58, 05:50, 06:33 and 06:41. Only **two were real**, and both were the
direct aftermath of a DHW run:

```
06:25-06:28  DHW, flow 51-52C, 2.6 kW electrical
06:29        DHW ends, 3-way valve returns to space heating
06:33-06:37  4 min run, flow overshoots to 33.7 vs a 32.2 setpoint, stops
06:41-06:45  4 min run, same thing
06:49-07:53  65 min clean modulating run, same outdoor temp, same setpoint
```

The circuit was still full of tank-temperature water, so the unit started,
overshot its leaving-water setpoint within a few minutes and stopped. Fifteen
minutes later, under materially identical conditions, it ran for over an hour.
Nothing about turndown caused those two stops.

Critically, **`I/U operation mode` reads `Heating` and `Defrost Operation` is
off for the entire duration of both runs**, so neither the original run-start
DHW check nor the mid-run exclusion added earlier catches them. Only elapsed
time since the DHW run ended distinguishes them.

Of the other two: 04:58 and 05:50 were not stops at all, but single samples
dipping below the analysis power threshold mid-run — finding 3 again.

So on this day the detector would have seen 4 short runs against a threshold
of 4 and **raised the curve, with the true count being zero.**

**Fixed:** `post_dhw_blackout_minutes` (default 20) excludes any run starting
within that window of a DHW run ending. The blackout is keyed strictly on DHW
runs, never on excluded runs generally, so a cycling spell cannot ratchet the
window forward and suppress real detections. Tests
`test_post_dhw_recovery_runs_excluded` and
`test_short_runs_count_again_after_blackout_expires` cover both halves.

## 14. The real cause is oversizing, and this app treats a symptom — CONFIRMED

Measured from 45 days of this house's own data (method and caveats in
[docs/house-model.md](docs/house-model.md)):

| | |
|---|---|
| Heat loss coefficient | **97 W/K** |
| Time constant | **~67 h** |
| Design heat loss (−3 °C / 21 °C) | **2.33 kW** |
| Installed capacity | 6.0 kW |
| **Oversize factor** | **2.6×** |

Minimum sustained electrical draw is ~250–400 W, which at the measured COP is
~1.4–2.2 kW of heat — already 60–95% of the *design-day* load, and roughly
double the load at 12 °C outdoor. The compressor physically cannot modulate
down to what this house needs for most of the heating season, and the measured
run-length distribution follows precisely: 70% of runs are short at 14–20 °C
outdoor, 45% at 11–14 °C, 30% at 2–5 °C.

This does not make the app pointless — shifting *where* the house sits in that
distribution is a real effect, and the 8–16 °C band is where most of the
heating season lives in this climate. But it bounds the achievable benefit, and
it means the honest framing is "reduces cycling in the mild band", never
"fixes short cycling". The interventions that would actually fix it are volume
(buffer tank) or hardware, neither of which is a control problem.

It also means **the README's efficiency claims should be read as upper
bounds**, and finding 11 (cost/benefit never closed) is now the most
commercially important open item: a 2.6× oversized unit on a 97 W/K house may
simply have a cycling floor that no curve adjustment can reach.

## 15. Every efficiency number here rests on an unverified heat meter — UNVERIFIED, HIGH IMPACT

Prompted by a third-party case study (Danny V Solar, *"I Used AI To Fix My
Heat Pump"*, 2026) in which a Samsung ASHP's own controller was found to
under-report ΔT by roughly 3.5 K against 6.0 K measured with an infrared
thermometer on the bare pipework — a ~60% under-reporting of heat output,
which moved the owner's apparent COP from 2.2 to ~3.5. The error was not in
the arithmetic; it was in the temperature sensors feeding it.

This project is exposed to exactly the same failure mode, and has done nothing
to rule it out. Verified by inspection:

```
sensor.flow_rate         15.0 L/min   (ESPAltherma "Flow sensor (l/min)")
sensor.delta_t            3.0 K       (flow_temp - return_temp)
15/60 x 4180 x 3.0   =   3135 W
sensor.heat_output_watts 3130 W       <- matches to 0.2%
```

So heat output is **computed** as flow-rate × ΔT × specific heat, from
ESPAltherma's own registers. It is not an independent measurement. The
arithmetic is right; the inputs are unaudited. And **finding 2b has already
established that this entity produces demonstrably wrong readings** — three in
a single session, including the `Target delta T heating` register this review
originally built a whole (retracted) finding on.

What depends on this number:

| Quantity | Value | Depends on heat meter? |
|---|---|---|
| Space-heating COP | 6.18 (2026-11-30) | **yes, directly** |
| `sensor.daily_scop` | 5.22 | **yes, directly** |
| Heat loss coefficient UA | 97 W/K | **yes** — fitted from daily heat delivered |
| Thermal capacity C | 6.5 kWh/K | **yes** — C = τ·UA |
| Oversize factor | 2.6× | **yes** — via UA |
| Time constant τ | ~67 h | **no** — free-running cooling, no heat input |
| Minimum modulation floor | ~250–400 W electrical | **no** — electrical side |
| Run lengths / cycling counts | all of them | **no** — frequency and power only |

τ and the cycling statistics are safe. **Everything describing efficiency or
house heat loss is provisional**, and if the metering is off by anything like
the margin in the case study, finding 14's "2.6× oversized" conclusion moves
substantially — a 60% under-read would put UA near 155 W/K and the oversize
factor near 1.6×, which is a different building and a different argument.

Two aggravating factors specific to this installation:

1. **ΔT is small, so the relative error is large.** Measured ΔT during space
   heating on 2026-11-30 ran 2–3.5 K. A plausible ±0.5 K sensor error is a
   15–25% heat error at ΔT 3, against ~8% at ΔT 6. This is a statement about
   *measurement fragility only* — it is emphatically **not** an argument for
   widening ΔT, which finding 2 retracted on sound physics.
2. **The flow rate is also an ESPAltherma register**, equally unaudited, and it
   enters the result linearly.

### Partially narrowed 2026-11-30: the two loggers are not independent, but the bias is now measured

Two things were checked in response to this finding.

**1. emoncms and ESPAltherma are the same measurement, not two.** The
assumption that having both allows a cross-check does not hold. Sampling both
simultaneously every 20 s:

```
    t |     ESPAltherma ft/rt/dT |       emoncms ft/rt/dT | diff dT
    0 |   31.80   26.90    4.90 |   31.90   27.00    4.90 |   -0.00
   20 |   31.80   26.90    4.90 |   31.80   26.90    4.90 |   +0.00
   40 |   30.50   26.90    3.60 |   30.50   26.90    3.60 |   +0.00
   60 |   31.30   26.90    4.40 |   30.50   26.90    3.60 |   -0.80   <- one-sample lag
   80 |   31.30   26.90    4.40 |   31.30   26.90    4.40 |   +0.00
  100 |   32.10   26.90    5.20 |   32.10   26.90    5.20 |   +0.00
  120 |   30.80   26.90    3.90 |   32.10   26.90    5.20 |   +1.30   <- one-sample lag
```

Four of seven samples match to 0.01 K and the three that do not are emoncms
showing ESPAltherma's *previous* value before catching up. `sensor.flow_temp`
is ESPAltherma's `Outlet PHE(R1T)` and `sensor.return_temp` is its
`Inlet temperature(R4T)`; emoncms is downstream of the same registers. One
sensor chain, two archives. Comparing them validates the pipeline, not the
measurement.

**2. Temperature sensing is sound; the flow rate is not.** A full
cross-probe analysis was run (tool and detail:
[heat-pump-foresight/docs/calibration.md](https://github.com/swalsh11/heat-pump-foresight/blob/main/docs/calibration.md)).
The installation does have two genuinely independent chains — the
ESPAltherma registers and a separate heat meter — so a real comparison is
possible.

Under the only valid condition (water circulating, compressor off, so both
pairs see the same water), 2736 samples of 30-second data over 10 days:

| Pair | Median | sd |
|---|---|---|
| esp flow − esp return | **+0.100 K** | 0.124 |
| heat meter flow − return | **−0.006 K** | 0.425 |
| hm flow − esp flow | −0.129 K | 0.276 |
| hm return − esp return | −0.024 K | 0.150 |

**All four water probes agree within 0.13 K.** At a working ΔT of 4.4 K the
+0.10 K differential is a ~2% heat error. Temperature is not this system's
problem, and the ~60% error mode from the case study is not present.

A warning for anyone repeating this: compared while the water is *stagnant*,
ESPAltherma shows a steady **+3.2 K** that never decays — which looks like a
huge probe bias and is not one. Idle stretches of 121.5 h and 91.8 h were
found, and even after five days with no heat input anywhere the ΔT swings
1.55 → 3.40 K **on a diurnal cycle**. A fixed bias cannot vary with time of
day; a real gradient driven by ambient and solar gain on the unit's casing
does. `Outlet PHE(R1T)` sits inside the casing, `Inlet(R4T)` nearer ambient.
There is no usable at-rest calibration here, and because heat is only
computed while flow > 0, none of it reaches COP.

**The flow rate is the real exposure.** The two sensors differ by a stable
factor — ratio **1.212** over 14,108 samples, 1.223 pump-only, fit
`hm = +0.010 + 1.2109 × esp` with R² = 0.971. Intercept ≈ 0 with slope 1.21
is a pure **gain** error holding across 5–20 L/min. Note **(22/20)² =
1.2100** against a measured 1.212: a velocity-measuring element configured
for the wrong pipe bore reproduces this almost exactly, so configuration is
the first thing to check, not the sensors.

Consequence: instantaneous space-heating COP is **5.69** via the heat meter
and **4.90** via ESPAltherma. On resolution (8236 distinct flow values vs 52;
step 0.0002 vs 0.3 L/min), probe-pair matching (0.006 K vs 0.100 K) and
Carnot plausibility (44–49% vs 37–42%, where a modern R32 monobloc at part
load belongs at 45–50%), **the heat meter is the more likely correct one at
roughly 70% confidence** — so this finding's headline figures probably stand
as published. But it is not settled, and if the heat meter is the one in
error then UA falls to ~83 W/K, design load to ~1.99 kW and the oversize
factor *rises* to 3.0×, which strengthens finding 14 rather than weakening
it.

**Metrology is not control.** The heat meter has no path into the control
loop; the Altherma acts on its own on-board sensors, which ESPAltherma reads.
So the unit's ΔT and leaving-water control — and therefore the start/stop
behaviour this whole project analyses — rest on temperature data good to
0.10 K. This app's detector uses compressor frequency, operating mode and
defrost state, none of which is affected. But if the *on-board flow sensor*
is the inaccurate one, the unit's own heat-output figure and its pump-speed
control inherit the 21% error, which is a control-side consequence worth
resolving.

**Recommended check**, mirroring the case study's method and cheap to do:
peel back the lagging at the flow and return pipes near the unit, measure both
with an IR thermometer or a clamp-on probe at matched positions while the
compressor is running steadily, and compare against `sensor.flow_temp` /
`sensor.return_temp`. Independently, verify the 15 L/min flow reading — at a
known steady heat output the two must reconcile. Until that is done, every
efficiency figure in this repository should be read as "as reported by the
unit", not "measured".

## 16. Analyses spanning more than one era compare different machines — CONFIRMED

The installation has run **three** heat pumps since monitoring began: a 9 kW
(Nov 2023 – Jan 2024), a 4.3 kW (Jan 2024 – ~Jul 2024), and the 6 kW
EBLA06E3V3 in place since. Full treatment, with era boundaries, evidence and a
load-matched comparison, in [docs/three-heat-pumps.md](docs/three-heat-pumps.md).

Two consequences for this review.

**The 2-year cycling trend produced earlier in this project is invalid.** It
spans all three units and silently attributes hardware changes to weather or
settings. It should not be cited.

**This house is the site of the paper this project's premise comes from.**
Domoney et al. (CATE 2024) stages 1–3 are the 9 kW, its radiator upgrade, and
the downsizing to 4.3 kW. The 6 kW is a fourth change the paper never covered,
and the control idea this app implements — raise flow temperature to break a
low-ΔT cycling loop — is the paper's own "proposed but not implemented"
suggestion, written against the 9 kW's behaviour, not the current machine's.

Re-measured independently from the raw feeds, three-week mid-winter windows,
60 s data, space heating only, load-matched by daily heat demand:

| 20–30 kWh/day band | COP | runs/day | mean run | short % |
|---|---|---|---|---|
| 9 kW | **2.86** | 36.9 | 20.3 min | **46.2%** |
| 4.3 kW | **4.97** | 16.1 | 28.3 min | **18.9%** |

That independently confirms the paper's central result: right-sizing lifted COP
74% and cut the short-run share by 60%, with no fabric change.

In the only load band where the 4.3 kW and 6 kW overlap (30–40 kWh/day), they
are **indistinguishable** — the 6 kW wins on COP in one winter and loses in the
other, wins on short-run share in one and loses in the other, on 3–9 day
samples.

**The most useful result for this project**, though, is within the 6 kW era.
At matched load (40–55 kWh/day), Jan 2025 gave COP 5.53 with 23.3% short runs
and Jan 2026 gave 4.83 with 15.0% — identical hardware, and a spread as large
as the entire 4.3-vs-6 kW difference. Whatever differed between those winters
(curve, schedule, commissioning) mattered as much as 1.7 kW of nameplate
capacity. **That is the strongest evidence this project has produced that
control work on this house is worth doing at all**, and it partially offsets
finding 14's argument that the problem is purely hardware.

One discrepancy is unresolved: the paper reports 1.5 cycles/day and a
68.2-minute mean cycle for stage 3, where re-measuring the same unit over the
same period gives 17.8 runs/day at a 29.6-minute mean. Those cannot both be
compressor starts — 1.5 × 68.2 min is ~7 kWh/day against 29.9 kWh measured —
so the paper counts something else, and its cycle figures must not be compared
directly with this repository's run counts. Its PR figures do compare sensibly
(5.02 published vs 4.79–4.97 re-measured).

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

## Live QA, 2026-11-30 — inconclusive, and why

`tests/qa_curve_response.py` was run observe-only, 08:10–12:33, three 90-minute
phases (A-baseline / B-induce / C-correct), inside a clean window between
Onecta schedule transitions.

```
phase         runs  short  short%   mean  turndn  tstat    LWsp
A-baseline       0      0    None   None       0      0   29.03
B-induce         1      0     0.0   19.5       0      0    28.70
C-correct        0      0    None   None       0      0    28.70
```

**Result: no usable data.** The preflight warned of exactly this —
`room thermostat is not calling for heat. If it stays off there will be no runs
to measure at all` — and it stayed off. Outdoor was 11.5–12.5 °C all day and
the room sat 0.6–2.2 K *above* its 19 °C setpoint, so there was no demand to
perturb. The single run recorded was DHW.

This is a property of the test design worth stating plainly: **the A/B/C
experiment requires heating demand it cannot create.** On a 97 W/K house
(finding 14) mild days produce no demand at all. The harness should either
refuse to start when the thermostat is open and the forecast is mild, or be
given the ability to raise the room setpoint to manufacture load — the latter
being a much more invasive thing for a test to do, and not currently in scope.

Until an armed run completes on a genuinely cold day, **the app's core causal
claim remains untested on real hardware.** The actuator chain is proven
(see "What *is* verified and solid"); the response of cycling behaviour to a
curve change is not.

## Recommended order of work

Items struck through are done; the numbering is kept so earlier notes still
resolve.

1. ~~**Stop raising until termination cause is classified** (finding 1).~~
   **Done 2026-11-30** — stop-cause classification added, fails closed on an
   unreadable signal. Still needs field validation.
2. **Run the QA experiment** in `tests/qa_curve_response.py` — attempted
   2026-11-30, inconclusive for lack of heating demand (see above). **Retry on
   the first day with a sustained outdoor temperature below ~8 °C** and a room
   that is actually calling for heat.
3. ~~**Re-run the backtest at a 150 W threshold** (finding 3).~~
   **Done 2026-11-30** — counts were badly inflated, but the ceiling-pegging
   result survives at every threshold. See the sweep table in finding 3.
4. ~~**Fix the restart amnesia and the stale-offset read** (findings 6, 7).~~
   Stale-offset read done; **finding 6 (restart clears the cooldown) is still
   open.**
5. **Cross-check any ESPAltherma register before relying on it** (finding 2b).
   The two the app depends on look right, but the entity has already produced
   three demonstrably wrong readings in one session.
6. **Decide the actuator-ownership question** (finding 2c) — **implemented
   2026-11-30 as option 2 (baseline + nudge, back off around setbacks); needs a
   dry-run shakedown across real setback transitions.** Preferring an
   option that works *with* the owner's setback rather than replacing it.
7. **Close the cost/benefit arithmetic** (findings 11 and 14). On a 2.6×
   oversized unit this may be the finding that decides whether the project is
   worth finishing in its current form.

Note that there is **no cheap lever waiting to be found here** — widening ΔT
was the obvious candidate and it costs the same ~2.5%/K in flow temperature
that raising the offset does (finding 2). If cycling on this house turns out to
be thermostat-driven (finding 1), the fix is more likely to be in Madoka's
hysteresis/setback behaviour than anywhere this app can currently reach.
