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
| C | **6 kW** (EBLA06E3V3) | ~2024-07-21 | present | 142 h data gap 07-15→07-21 **only** — see caveat |

**The A→B boundary is solid**: a 62-hour outage followed by an unmistakable
step down in every capacity signature.

**The B→C boundary is inferred and weak.** No capacity signature distinguishes
the 4.3 kW from the 6 kW — not peak heat output, not peak flow rate, not
minimum modulated output (p02 of space-heating output sits at 1.25–2.2 kW
across the whole of 2024-02 → 2026-11, varying with season rather than
hardware). Those Altherma 3 M units share a chassis and compressor family, so
this is unsurprising. The date rests entirely on a 142-hour data gap in July
2024, during which the system would have been largely idle anyway. **Confirm
against installation paperwork before citing it.**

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

- The outdoor-temperature feed only begins **2025-10-31** and the DHW state
  flag **2025-10-30**, so neither is available for eras A or B. Outdoor
  temperature is substituted by daily space-heating energy as a load proxy,
  and DHW is classified by flow temperature ≥ 44 °C.
- All heat figures come from the separate heat meter, which is the more likely
  accurate of the two flow measurements but is not proven so — see
  [the calibration analysis](https://github.com/swalsh11/heat-pump-foresight/blob/main/docs/calibration.md).
  A 21% flow-rate question remains open. It applies uniformly across eras, so
  it affects absolute COP but not the comparison between eras.
- Era B contains only one mid-winter month (Feb 2024) before the probable July
  2024 swap, so cold-weather 4.3 kW data is scarce. That is the main reason the
  B-vs-C comparison is weak and will not improve.
