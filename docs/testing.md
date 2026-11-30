# Testing

← back to [README](../README.md)

## Test / backtest it yourself

```bash
pip install -r requirements.txt
cd tests
python3 test_core.py                                    # synthetic unit tests
python3 test_setback_coexistence.py                     # setback-coexistence simulations (or: pytest tests/)
EMONCMS_KEY=<your emoncms readkey> python3 replay.py 2026-11-13 2026-11-22   # real-data backtest
```

Expects the same emoncms feed layout as a typical heat-pump-cycling logging
setup (`total_electric_Power`, `outdoor`, `DHW state`) — adjust the `FEEDS`
dict in `tests/replay.py` for a different feed layout, or swap in HA recorder
history if your installation retains attribute-level history for the
equivalent sensor (the reference HA instance this was built against does not
retain it for its ESPAltherma sensor, which is why the backtest uses emoncms
instead).

## Live QA experiment (`tests/qa_curve_response.py`)

The whole app rests on one causal claim: lowering the curve reduces lift, so
demand drifts under the compressor's minimum turndown and cycling gets
*worse*; raising the curve increases lift, the compressor climbs off its
floor, and cycling gets *better*. `tests/qa_curve_response.py` tests that
claim directly, in both directions, on the real heat pump, with guardrails.

It runs three phases: **A** baseline (offset left where it is), **B** induce
(offset lowered by `--induce-step`, default −3 K), **C** correct (offset
raised by `--correct-step`, default +3 K) — 90 minutes per phase by default.
It also classifies **every run by why it stopped**, which is the question
[REVIEW.md](../REVIEW.md) finding 1 says matters most: raising the curve can
only fix turndown-driven stops, and if stops are thermostat-driven (room
satisfied) raising the curve shortens runs instead. That termination-cause
breakdown is the most useful output even when the A/B/C result is ambiguous.

```bash
cd tests
python3 qa_curve_response.py                      # observe only, no writes, safe any time
python3 qa_curve_response.py --arm --phase-minutes 90   # live, writes the offset
```

Safety: without `--arm` nothing is ever written — it only observes and
classifies. The offset is hard-clamped to `[-4, +4]` regardless of arguments,
the starting offset is always restored on exit (including on Ctrl-C and on any
unhandled exception), and the run aborts if ESPAltherma goes stale or if
DHW/defrost dominates a phase. For a meaningful run it wants space heating
enabled, outdoor temperature in the 8-16°C band where cycling actually happens
on the reference house, and the heating actually calling at least some of the
time; the script checks these preconditions and warns.
