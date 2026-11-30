# How it works

← back to [README](../README.md)

## Why

Short-cycling on a modulating heat pump is almost always heat demand falling
below the compressor's minimum turndown, not a fault — see the design skill
for the full mechanism. The practical fix is usually to raise the flow
temperature a little at the affected outdoor temperatures, which raises the
compressor's required lift and pushes it away from its minimum-Hz floor. This
project automates *detecting* the problem live and *applying* that fix in
small, safe, reversible steps, instead of a human watching logs for days and
manually nudging a curve.

It deliberately does **not** touch the room setpoint — see the design skill
for why that doesn't address the actual mechanism.

**What this actually looks like**, real power and flow/return-temp traces
from the reference house. Both windows below are verified single-regime
(the house's own internal operating-state flag and DHW flag confirmed
constant for the entire window, not just at the start — an earlier draft of
this graph spliced two different regimes together without that check and
gave a misleading picture; this one doesn't):

![Healthy run vs short-cycling, power, flow/return temp, and estimated COP, both verified single-regime](../graphs/short_cycling_example.png)

The healthy run (11.5°C outdoor, 285 min) holds ΔT(flow−return) at
**5.2°C ± 0.6** the entire time — flow and return move together in a tight,
stable band. The short-cycling example (34 consecutive runs, 6.5-14°C)
averages only **2.4°C** ΔT while running and **collapses to ~0.5°C** each
time it shuts off — flow spikes up, dives back down to meet return, repeat.
That's not just a power-draw pattern, it's the actual controller-shutdown
mechanism: Domoney et al. found the compressor "can't sustain ΔT > ~2.5°C"
before perceiving load met and switching off — this house's own data matches
that almost exactly.

The bottom row of each pair is an **estimated COP** (flow rate isn't logged
historically — only flow/return temp — so this assumes a constant 10 L/min;
the absolute number depends on that assumption, the ~2x gap and the
collapse-to-near-zero at each shutoff don't). Healthy run: COP holds around
**6.3** while running. Short-cycling: averages only **2.9** while running,
and that's before counting the dead time between cycles that a
compressor-on-only average doesn't capture — the true cycling-inclusive
figure is worse again.

This project is a direct implementation of an idea proposed, but not built,
in Leon Domoney et al.'s field-trial paper *"Optimizing Residential Air
Source Heat Pump Performance: Insights from Generation, Emission and Load
Matching"* (Comfort at the Extremes 2024 / CATE 2024): *"let the AWHP
temporarily raise flow temp... to break a low-ΔT short-cycling loop."* See
the [benchmark section](evidence.md) for how this app's approach compares to
that paper's own measured results.

## How it works

- **Detector** (`apps/anti_short_cycle/core.py` — `ShortCycleDetector`, no HA
  dependency): tracks compressor-on/off runs, classifies "short" as ≤5 min
  (configurable), excludes DHW cycles, and keeps a rolling-window count of
  short runs.
- **Live wiring** (`apps/anti_short_cycle/anti_short_cycle.py` — the AppDaemon
  app):
  - Reads `sensor.althermasensors` (ESPAltherma via MQTT/local — no API rate
    limit) — specifically the `INV frequency 1 (rps)` attribute as the
    compressor-on signal, and `I/U operation mode` to exclude DHW.
  - When short-cycling crosses the threshold, writes
    `climate.altherma_leaving_water_offset` (Onecta cloud gateway — rate
    limited to ~200 calls/day, checked via
    `sensor.altherma_gateway_ratelimit_remaining_day` before every write).
  - Steps back down again after a sustained quiet period, so the efficiency
    cost of a raised curve doesn't become permanent.
  - **Starts in `dry_run: true`** — logs and exposes what it *would* do via
    `sensor.anti_short_cycle_guardian`, never writes the entity, until you
    explicitly flip it off in your `apps.yaml`.
- **Offline validation** (`tests/replay.py`): replays the exact same
  `core.ShortCycleDetector` logic against real historical data from emoncms,
  so you can see what it *would* have done on a known cycling episode before
  trusting it live.

## Safety notes

- Bounded offset range (`min_offset_c` / `max_offset_c`), bounded step size,
  and a cooldown between any two adjustments — it cannot run away.
- Never writes anything while `dry_run: true`.
- Does not own the offset entity exclusively: with `coexist_with_setback` it
  tracks the external baseline, applies its change as a delta, and backs off
  around setback transitions. See [Configuration](configuration.md#setback-coexistence).
  Untested on hardware.
- Checks the Onecta daily rate-limit budget before every write and skips
  (logging why) if it's running low.
- Optional `pause_entity` config key (an `input_boolean`) as a manual
  kill-switch without touching code or restarting AppDaemon.
- This only ever adjusts the weather-compensation curve offset, never the
  room setpoint or DHW settings.
