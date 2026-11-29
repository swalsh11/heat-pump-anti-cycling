# heat-pump-anti-cycling

An AppDaemon app for Home Assistant that watches a Daikin Altherma heat pump
for short-cycling live and nudges the weather-compensation curve
(leaving-water offset) to stop it — automatically, within safe, bounded,
rate-limited steps. Built as a companion automation to
[heat-pump-design-skill](https://github.com/swalsh11/heat-pump-design-skill).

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

## How it works

- **Detector** (`apps/core.py` — `ShortCycleDetector`, no HA dependency):
  tracks compressor-on/off runs, classifies "short" as ≤5 min (configurable),
  excludes DHW cycles, and keeps a rolling-window count of short runs.
- **Live wiring** (`apps/anti_short_cycle.py` — AppDaemon app):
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
    explicitly flip it off in `apps/apps.yaml`.
- **Offline validation** (`tests/replay.py`): replays the exact same
  `core.ShortCycleDetector` logic against real historical data from emoncms,
  so you can see what it *would* have done on a known cycling episode before
  trusting it live.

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

![short-cycling backtest](graphs/short_cycling_backtest.png)
![offset over time](graphs/offset_over_time.png)

## Install

1. Copy `apps/core.py` and `apps/anti_short_cycle.py` into your AppDaemon
   `apps/` directory (alongside your other apps), and merge `apps/apps.yaml`'s
   `anti_short_cycle:` block into your `apps.yaml`.
2. Confirm your installation exposes equivalent entities:
   - A sensor with `INV frequency 1 (rps)` and `I/U operation mode`
     attributes (ESPAltherma's HA auto-discovery sensor, typically
     `sensor.althermasensors`).
   - A writable `climate.*` entity for the leaving-water/flow-temp offset
     (from a Daikin Onecta-backed gateway integration).
   - Rename the `ALTHERMA_SENSOR` / `OFFSET_ENTITY` / `RATELIMIT_SENSOR`
     constants at the top of `anti_short_cycle.py` to match your entity IDs
     if they differ.
3. Restart AppDaemon. Watch `sensor.anti_short_cycle_guardian` and the
   AppDaemon log for a while with `dry_run: true` (the default).
4. Tune `short_run_threshold` / `rolling_window_hours` per the backtest
   finding above, using `tests/replay.py` against your own exported history.
5. Only once you agree with what it's been logging, set `dry_run: false`.

## Test / backtest it yourself

```bash
cd tests
EMONCMS_KEY=<your emoncms readkey> python3 replay.py 2026-11-13 2026-11-22
```

Requires `matplotlib` (see `requirements.txt`). Expects the same emoncms feed
layout as `~/heatpump-cycling` on the reference setup (`total_electric_Power`,
`outdoor`, `DHW state`) — adjust the `FEEDS` dict in `tests/replay.py` for a
different feed layout, or swap in HA recorder history if your installation
actually retains attribute-level history for the equivalent sensor (this
project's reference HA instance does not retain it for its ESPAltherma
sensor, which is why the backtest uses emoncms instead).

## Safety notes

- Bounded offset range (`min_offset_c` / `max_offset_c`), bounded step size,
  and a cooldown between any two adjustments — it cannot run away.
- Never writes anything while `dry_run: true`.
- Checks the Onecta daily rate-limit budget before every write and skips
  (logging why) if it's running low.
- Optional `pause_entity` config key (an `input_boolean`) as a manual
  kill-switch without touching code or restarting AppDaemon.
- This only ever adjusts the weather-compensation curve offset, never the
  room setpoint or DHW settings.

## License

MIT — see `LICENSE`.
