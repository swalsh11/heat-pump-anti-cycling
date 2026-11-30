# Evidence and benchmarks

← back to [README](../README.md)

## Benchmark against other anti-cycling approaches

| Approach | Mechanism | Published / measured impact | Adaptive? |
|---|---|---|---|
| Leon Domoney et al., CATE 2024 (right-sizing) — already cited in `heat-pump-design-skill` | Permanently match generator + emitter + load so cycling doesn't happen at all | PR (heat/elec) 1.85 → 5.02 (+171%) across their 3 stages — but that bundles resizing *and* better emitter ΔT, not an isolated cycling-only effect | N/A — one-time hardware/resizing fix, not a control algorithm |
| *Domoney et al.'s own proposed (explicitly unimplemented) control idea* | "Let the AWHP temporarily raise flow temp... to break a low-ΔT short-cycling loop" | Not quantified — flagged by the authors as future work | Yes, in concept — **this is the exact mechanism this project implements** |
| **heat-pump-anti-cycling (this project)** | Detect short-cycling live, raise the flow-temp offset in small bounded steps, recover once quiet | Modelled ~5-12% seasonal SCOP gain on the reference house (cost side: Heat Geek's own quoted ~2.5% COP loss per 1K flow-temp rise; benefit side: Bagarella 2016 startup-penalty model — see the design skill for derivation and a measured instance of the 2.5%/K figure); not yet independently measured in production | **Yes** — rolling-window detection, cooldown-gated, automatic recovery |
| Fixed minimum on/off timer (industry standard — e.g. Trane Symbio ~3-5 min, Mysa 5 min off, Bosch/Cielo configurable) | Blocks a restart for a fixed delay, regardless of whether the compressor is actually below its turndown floor | Not a fix for the mismatch, just a delay on it — can leave the room under-heated if demand was real | No — same delay every time, not demand-aware |
| [EA Technology / DECC, *"The Effects of Cycling on Heat Pump Performance"*](https://assets.publishing.service.gov.uk/government/uploads/system/uploads/attachment_data/file/65695/7389-effects-cycling-heat-pump-performance.pdf) (R. Green, Project 46640, Nov 2012) | Design systems (buffer sizing, zone/TRV layout) to guarantee ≥6 min runs | **Measured**, fixed-speed-compressor ASHP, UK test house: COP ~1.3–2.2 on forced 2.2–4 min short runs vs ~2.1–2.9 on long runs at matched outdoor temperature (their Fig. 2.5) — recommends designing for a 6 min minimum run time as the point this penalty becomes acceptable | No — a static design target, not a live control loop |

Two further figures are commonly cited in secondary sources (Sakellari et al.,
*Int. J. Refrigeration* 2006 — ASHP cycling losses ~1-2%, GSHP ground-recovery
gains up to ~5%; a Purdue/LBNL zero-superheat active charge control study —
5.8-8.0% seasonal savings) but I couldn't pull the primary papers to verify
the exact numbers directly, so treat those two as pointers to chase down
rather than confirmed figures.

**Reading the comparison**: the EA Technology data is the only *measured*
COP-vs-runtime dataset found so far, and it's a reassuring order-of-magnitude
match for this project's own modelled estimate — but it's measured on
fixed-speed, on/off compressors forced to cycle by closing TRVs, not an
inverter/modulating compressor falling below its minimum turndown via a
weather-comp curve (the Altherma's actual failure mode). Fixed-speed cycling
is a harsher step-change (full power instantly, vs. an inverter ramping),
so if anything the EA Technology numbers likely overstate the penalty for a
modulating unit like this one targets — treat the ~5-12% seasonal estimate
above as the more applicable figure, with the EA Technology data as
directional corroboration that the mechanism and its rough scale are real,
not as a like-for-like benchmark.

## Backtest result (included, `graphs/`)

Replayed against 2026-11-13 → 2026-11-22 (covers a known setback-change
cycling episode on the reference house): the detector picks up excessive
short-cycling almost immediately and escalates the offset in five steps to
its configured ceiling (+5°C) by Nov 17, where it stays — cycling on this
house never dropped quiet for a full 48h recovery window in this period.

**Takeaway for anyone deploying this**: the out-of-the-box defaults
(`short_run_threshold: 4` per 3h) are tuned to be sensitive, and on a house
with chronically high baseline cycling they will peg the offset at its
ceiling and stay there rather than settling. Run in `dry_run` for at least a
week first, look at `sensor.anti_short_cycle_guardian`'s history and the
`tests/replay.py` output against your own exported data, and raise
`short_run_threshold` (and/or `rolling_window_hours`) until the *normal*
baseline sits comfortably under it — only short-cycling above your house's
own normal should trigger an adjustment.

![short-cycling backtest](../graphs/short_cycling_backtest.png)
![offset over time](../graphs/offset_over_time.png)

## References

- Domoney, L., Kinnane, O., Khan, S.A., O'Donovan, A., Colclough, S., Lennon,
  D., O'Sullivan, P. — *"Optimizing Residential Air Source Heat Pump
  Performance: Insights from Generation, Emission and Load Matching,"*
  Comfort at the Extremes 2024 (CATE 2024). The source of this project's core
  idea — see ["Why"](how-it-works.md).
- Green, R. — *"The Effects of Cycling on Heat Pump Performance,"* EA
  Technology for DECC, Project 46640, November 2012.
- Bagarella, G. et al. (2016) — compressor startup efficiency penalty, cited
  in Domoney et al. above.
