# Three heat pumps, one house: what the capacity change actually did

The reference installation has run **three different heat pumps** since
monitoring began in November 2023. That makes it an unusually clean natural
experiment on oversizing — the fabric, emitters (after stage 2), occupancy and
monitoring chain are all held constant while generation capacity changes.

It also means **any analysis in this repository that spans more than one era
and does not say so is comparing different machines.** The 2-year cycling
trend produced earlier in this project has that flaw and should not be relied
on.

## The sequence

| Era | Unit | From | To | Evidence for the boundary |
|---|---|---|---|---|
| A | **9 kW** | 2023-11-20 (monitoring starts) | 2024-01-26 | — |
| B | **4.3 kW** | 2024-01-29 | ~2024-07-15 | 62 h data gap 01-26→01-29; p99 flow 42.1→26.6 L/min, p99 heat 14.9→9.9 kW, max heat 17.0→10.1 kW |
| C | **6 kW** (EBLA06E3V3) | 2024-07-21 | present | 141 h outage 07-15 19:00 → 07-21 16:00, **confirmed by the owner as a late-July 2024 swap** |

**The A→B boundary is solid**: a 62-hour outage followed by an unmistakable
step down in every capacity signature.

**The B→C boundary is confirmed by the owner** as a late-July 2024 swap,
matching a 141-hour outage from 2024-07-15 19:00 to 2024-07-21 16:00 — the
system came back up on 21 July, which is taken as era C's start.

Worth recording that **no capacity signature distinguishes the 4.3 kW from the
6 kW** — not peak heat output, not peak flow rate, and not minimum modulated
output (p02 of space-heating output sits at 1.25–2.2 kW across the whole of
2024-02 → 2026-11, varying with season rather than hardware). Those Altherma
3 M units share a chassis and compressor family. Two consequences: the date had
to come from the owner rather than the data, and the 1.7 kW of nameplate
difference does not show up as a difference in what the machine can actually
deliver or turn down to.

## Relationship to the published field trial

This house is the site of Domoney et al., *"Optimizing Residential Air Source
Heat Pump Performance: Insights from Generation, Emission and Load Matching,"*
CATE 2024 — the paper this project's whole premise is drawn from. Its three
stages are era A and era B:

| Paper stage | Change | PR | Mean cycle | Cycles/day |
|---|---|---|---|---|
| 1 | 9 kW, original radiators | 1.85 | 20.8 min | 13.2 |
| 2 | 9 kW, radiators upgraded (2.6→3.7 kW @ ΔT35) | 3.21 | 22.2 min | 11.6 |
| 3 | **downsized to 4.3 kW** | **5.02** | **68.2 min** | **1.5** |

So **era C — the 6 kW running today — is a fourth change the paper never
covered.** And the control idea this app implements is the paper's own
"proposed but not implemented" suggestion: temporarily raise flow temperature
to break a low-ΔT cycling loop. That proposal was written against era A's
behaviour (9 kW, ΔT collapsing below 2.5 K), not against the machine the app
is now running on.

## Independent re-measurement from the raw feeds

Three-week mid-winter windows per era, 60-second data, space heating only
(DHW classified out by flow temperature ≥ 44 °C), compressor-on threshold
150 W, heat from the separate heat meter:

| Era / window | days | SH kWh/d | elec/d | COP | runs/d | mean min | med min | short % |
|---|---|---|---|---|---|---|---|---|
| 9 kW, Dec 2023 | 21 | 21.8 | 8.17 | **2.67** | 28.2 | 19.7 | 8.0 | 47.4% |
| 4.3 kW, Feb 2024 | 21 | 29.9 | 6.25 | **4.79** | 17.8 | 29.6 | 27.0 | 23.1% |
| 6 kW, Jan 2025 | 21 | 49.2 | 9.36 | **5.25** | 23.5 | 27.2 | 22.0 | 24.7% |
| 6 kW, Jan 2026 | 21 | 45.6 | 9.60 | **4.75** | 21.2 | 29.5 | 24.0 | 17.3% |

Run-length distribution (% of space-heating runs):

| Era | 0–5 | 5–10 | 10–20 | 20–40 | 40–70 | 70+ min |
|---|---|---|---|---|---|---|
| 9 kW Dec 2023 | **28.2%** | 22.9% | 9.1% | 21.4% | 18.0% | 0.3% |
| 4.3 kW Feb 2024 | 22.8% | 5.6% | 11.3% | 25.5% | **33.8%** | 1.1% |
| 6 kW Jan 2025 | 22.5% | 9.7% | 13.6% | 22.5% | 31.2% | 0.4% |
| 6 kW Jan 2026 | **15.5%** | 11.9% | 13.0% | 24.0% | **35.4%** | 0.2% |

### Load-matched, which is the only fair comparison

Those windows differ enormously in demand (21.8 to 49.2 kWh/day), and demand
drives run length directly. Grouping individual days by space-heating energy:

**20–30 kWh/day** — the 9 kW vs 4.3 kW overlap:

| Era | days | kWh/d | COP | runs/d | mean min | short % |
|---|---|---|---|---|---|---|
| 9 kW | 11 | 24.5 | **2.86** | 36.9 | 20.3 | **46.2%** |
| 4.3 kW | 9 | 26.8 | **4.97** | 16.1 | 28.3 | **18.9%** |

**30–40 kWh/day** — the 4.3 kW vs 6 kW overlap, the *only* one that exists:

| Era | days | kWh/d | COP | runs/d | mean min | short % |
|---|---|---|---|---|---|---|
| 4.3 kW | 9 | 34.4 | 4.79 | 20.0 | **32.9** | 18.4% |
| 6 kW 2025 | 6 | 36.2 | **5.67** | 21.3 | 24.1 | 29.5% |
| 6 kW 2026 | 3 | 39.0 | 4.37 | 17.3 | 28.2 | **10.0%** |

## Definitive comparison: matched on outdoor temperature

The load-matched tables above were a workaround for missing outdoor data. They
are superseded by this, built from Home Assistant hourly statistics, which do
cover all three eras. `sensor.inv_frequency_1_rps` — the live detector's exact
input — is available hourly from 2023-02-21 to 2025-10-26.

Hourly min/max cannot segment runs, but it gives a clean era-comparable
cycling proxy: **an hour where compressor frequency min = 0 while max > 0 is
an hour in which the compressor stopped.** "Cycled %" below is the share of
*running* hours in which it stopped at least once. Space heating only (flow
temp < 44 °C).

| Outdoor | Era | Run hrs | Cycled % | Mean Hz | ΔT | COP | Flow max |
|---|---|---|---|---|---|---|---|
| −2 to 2 °C | 9 kW | 48 | 77.1% | 28.7 | 1.72 | 2.46 | 27.6 |
| | 6 kW | 89 | 95.5% | 37.7 | 4.66 | 3.66 | 22.8 |
| 2–5 °C | 9 kW | 163 | 85.3% | 19.2 | **0.99** | **1.53** | 30.0 |
| | 4.3 kW | 52 | **50.0%** | 25.4 | 5.46 | 5.17 | 14.2 |
| | 6 kW | 230 | 76.5% | 27.4 | 4.92 | **5.32** | 18.9 |
| 5–8 °C | 9 kW | 328 | 97.9% | 13.9 | **0.22** | **1.14** | 30.6 |
| | 4.3 kW | 211 | **61.6%** | 19.6 | 4.79 | 5.06 | 12.9 |
| | 6 kW | 439 | 62.9% | 20.9 | 4.98 | **5.67** | 18.5 |
| 8–11 °C | 9 kW | 538 | 96.3% | 11.4 | 0.63 | 1.50 | 30.6 |
| | 4.3 kW | 258 | **62.4%** | 15.1 | 4.08 | 4.79 | 11.0 |
| | 6 kW | 492 | 67.9% | 16.3 | 4.40 | **5.71** | 18.5 |
| 11–15 °C | 9 kW | 313 | 92.0% | 7.9 | 0.75 | 1.73 | 30.6 |
| | 4.3 kW | 339 | **74.6%** | 11.6 | 3.18 | 4.29 | 15.3 |
| | 6 kW | 723 | 84.5% | 11.8 | 3.31 | **5.02** | 22.5 |

### Correction: that table uses ESPAltherma, which changed with each unit

The COP and ΔT columns above come from `sensor.cop` and R1T/R4T — all
ESPAltherma, which reads **the heat pump's own sensors**. Those changed with
every swap, so the table compares three different instruments. The
compressor-frequency "cycled %" column is safe (min=0/max>0 is a
zero-versus-nonzero test, immune to calibration), but the efficiency columns
are not.

No probe-calibration data exists for eras A or B at all: the bias measurement
needs circulating-no-heat conditions with both chains logging sub-minute, and
ESPAltherma only reached emoncms on 2025-10-30. **The 21% flow-rate gain error
is a 6 kW-era figure only.** Hourly-mean flow ratios do suggest the
ESPAltherma-vs-heat-meter relationship moved across eras (~1.03 → ~1.12 →
~1.25), which is consistent with three different flow sensors.

**So cross-era work must use the separate heat meter alone** — the one
physically unchanged instrument. Its absolute calibration is open, but the
comparison between eras is valid even when the absolute level is not.

### Outdoor-matched, heat meter only — the authoritative version

| Outdoor | Era | n | COP | ΔT | Flow L/min | Heat W |
|---|---|---|---|---|---|---|
| 3–6 °C | 9 kW | 26 | **2.21** | **1.95** | 16.9 | 2249 |
| | 4.3 kW | 67 | 4.34 | 6.58 | 7.8 | 3761 |
| | 6 kW | 390 | **4.58** | 6.21 | 8.6 | 4152 |
| 6–9 °C | 9 kW | 43 | **3.11** | **1.60** | **30.5** | 3315 |
| | 4.3 kW | 170 | 4.96 | 5.36 | 7.8 | 3324 |
| | 6 kW | 948 | **5.19** | 5.17 | 8.4 | 3329 |
| 9–12 °C | 9 kW | 73 | **3.58** | **1.65** | **35.7** | 3976 |
| | 4.3 kW | 184 | 5.35 | 4.41 | 7.8 | 2627 |
| | 6 kW | 1111 | **5.79** | 4.19 | 8.5 | 2802 |
| 12–16 °C | 4.3 kW | 119 | 5.67 | 3.41 | 12.3 | 2504 |
| | 6 kW | 418 | **6.51** | 3.25 | 17.6 | 3321 |

Two figures change materially against the ESPAltherma version:

- **The 9 kW's COP was 2.21–3.58, not ~1.1.** The ~1.1 figure is an artefact
  of that unit's own flow sensor. The paper's PR 1.85 sits below even the
  heat-meter reading. Absolute stage-1 efficiency should be treated as
  uncertain; the direction and mechanism are what the data establishes.
- **The 6 kW beats the 4.3 kW on COP in all four bands** (4.58/4.34,
  5.19/4.96, 5.79/5.35, 6.51/5.67) on the unchanged instrument. That result
  now stands on firmer ground than the load-matched attempt.

### The 9 kW's pathology is visible in one column

**ΔT of 1.60–1.95 K at 30.5–35.7 L/min** on the heat meter (0.22–0.99 K on
ESPAltherma). That is the ΔT-starvation mechanism
caught in the act: gross overpumping collapsed the temperature difference, the
controller read flow/return ΔT as "load met" and shut down, and 92–98% of
running hours contained a stop. The 4.3 kW and 6 kW both run ΔT 3.2–5.5 K at
11–23 L/min and cycle far less.

Note the pump setting, not just the capacity: on the heat meter the 9 kW moved
**30.5–35.7 L/min** through the very emitters where both later units run at
**7.8 L/min** — four times the flow. Part of stage 1's failure was a pump
running far too fast for the emitters it was feeding, and that alone collapses
ΔT. When diagnosing suspected oversizing, check flow rate against emitter
capacity before blaming the compressor.

### The 4.3 kW vs 6 kW trade-off

Unlike the earlier load-matched attempt, which was inconclusive, this is
consistent and points both ways:

- **The 4.3 kW cycles less, in every band** — 50.0% vs 76.5%, 61.6% vs 62.9%,
  62.4% vs 67.9%, 74.6% vs 84.5%. Right-sizing does reduce cycling, as
  expected.
- **The 6 kW has a higher COP, in every band** — 5.32 vs 5.17, 5.67 vs 5.06,
  5.71 vs 4.79, 5.02 vs 4.29.

So the 6 kW is not simply "too big": it cycles more and is more efficient while
doing it. Plausible contributors are a larger heat exchanger relative to duty,
different pump settings (18–23 vs 11–15 L/min), and two more years of
commissioning refinement. This is a genuine trade, not a regression, and it
retires the earlier claim that the 6 kW was a step backwards.

### Caveat on the 9 kW's COP

Of the three eras, the 9 kW's efficiency numbers are the least trustworthy.
`sensor.cop` is derived from flow × ΔT, and at ΔT 0.22 K a 0.1 K probe
differential bias — the figure measured in
[the calibration analysis](https://github.com/swalsh11/heat-pump-foresight/blob/main/docs/calibration.md)
— is a ~45% error in heat output. The direction is independently corroborated
by the paper's PR 1.85 for stage 1, and the physical story (ΔT collapse,
near-continuous cycling, 30 L/min) is unambiguous. But treat "COP 1.14" as
"COP somewhere near 1–2", not as a precise figure.

## Conclusions

**1. The 9 kW → 4.3 kW downsizing was transformative, and this independently
confirms the paper.** At matched load, COP rose from 2.86 to 4.97 (+74%), runs
per day more than halved (36.9 → 16.1), and the short-run share fell from
46.2% to 18.9%. The direction, magnitude and mechanism all replicate.

**2. The 4.3 kW → 6 kW change is not resolvable from this data, and is
probably not a regression.** In the single overlapping load band the 6 kW
beats the 4.3 kW on COP in one year and loses in the other; it beats it on
short-run share in one year and loses in the other. Sample sizes are 3–9 days.
*An earlier claim in this project that the 6 kW was "a regression from the
4.3 kW" is withdrawn — it was made before this comparison was run and the
data does not support it.*

**3. Settings now matter as much as the remaining capacity difference.** Within
era C at matched load (40–55 kWh/day), Jan 2025 gave COP 5.53 / 23.3% short
runs and Jan 2026 gave 4.83 / 15.0% — same hardware, and a spread comparable
to the entire 4.3-vs-6 kW difference. Whatever changed between those winters
(curve, schedule, commissioning) had as much effect as 1.7 kW of nameplate.
That is an argument *for* control work on this house, and it is the strongest
one this project has produced.

**4. The headline oversizing argument still holds, but it is era A's story.**
The 2.6× figure in [REVIEW.md](../REVIEW.md) finding 14 describes the 6 kW
against a ~2.3 kW design load. The measured 46% short-run share at 9 kW versus
19% at 4.3 kW is what oversizing looks like, and today's 15–25% at 6 kW is
much closer to the right-sized machine than to the 9 kW.

## Unresolved discrepancy with the paper

The paper reports **1.5 cycles/day and a 68.2-minute mean cycle** for stage 3.
My re-measurement of the same unit over Feb 2024 gives **17.8 runs/day, mean
29.6 min**. These cannot both describe compressor starts: 1.5 × 68.2 min is
102 minutes of running per day, which at 4.3 kW is ~7 kWh, against 29.9 kWh/day
measured.

So the paper's "cycles" almost certainly counts something else — heating
periods rather than compressor starts, or a specific short monitoring window.
Without its methodology section this cannot be reconciled, and **the paper's
cycle figures should not be compared directly against this repository's
run counts.** The PR/COP figures do compare sensibly (paper 5.02 for stage 3,
re-measured 4.79–4.97) and the direction of every effect agrees.

## Method notes and limits

- **emoncms** carries no outdoor temperature or DHW state before 2025-10-30:
  its original chain (feeds 489802-489807, from 2023-11-20, at 10-second
  resolution) is heat meter and electricity only, and every ESPAltherma feed
  was added in October 2025. The load-matched tables above were therefore built
  with daily space-heating energy as an outdoor-temperature proxy, and DHW
  classified by flow temperature ≥ 44 °C.
- **Home Assistant long-term statistics do go back to 2023-02-21**, and cover
  all three eras: `sensor.outdoor_air_temp` (17,518 hourly rows from
  2023-11-16), `sensor.cop`, `sensor.flow_sensor_l_min`,
  `sensor.dhw_temperature_r5t` and `sensor.target_delta_t_heating`. These are
  hourly mean/min/max, which is enough to match eras on outdoor temperature
  but not to segment runs. Combined with emoncms's 10-second power history,
  that makes a properly outdoor-matched comparison possible; the load-matched
  tables above are the earlier, weaker version and are retained for continuity.
- All heat figures come from the separate heat meter, which is the more likely
  accurate of the two flow measurements but is not proven so — see
  [the calibration analysis](https://github.com/swalsh11/heat-pump-foresight/blob/main/docs/calibration.md).
  A 21% flow-rate question remains open. It applies uniformly across eras, so
  it affects absolute COP but not the comparison between eras.
- Era B contains only one mid-winter month (Feb 2024) before the probable July
  2024 swap, so cold-weather 4.3 kW data is scarce. That is the main reason the
  B-vs-C comparison is weak and will not improve.
