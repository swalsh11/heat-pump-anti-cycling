# 🛡️ Anti Short-Cycle Guardian

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/hacs/integration)
[![AppDaemon](https://img.shields.io/badge/AppDaemon-app-41BDF5.svg)](https://appdaemon.readthedocs.io/)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=swalsh11&repository=heat-pump-anti-cycling&category=appdaemon)

**This is a [Home Assistant](https://www.home-assistant.io/) integration** —
specifically an [AppDaemon](https://appdaemon.readthedocs.io/) app, installable
through [HACS](https://hacs.xyz/). It watches a Daikin Altherma heat pump for
short-cycling live and nudges the weather-compensation curve (leaving-water
offset) to stop it — automatically, in safe, bounded, rate-limited steps.
Companion to [heat-pump-design-skill](https://github.com/swalsh11/heat-pump-design-skill)
— see its `heat-pump-design` folder for the ΔT-starvation mechanism this
automates a fix for, and `heat-pump-monitoring` for the manual diagnosis
method this app runs live instead of by hand.

> **Hardware/integration scope**: built and tested specifically against a
> **Daikin Altherma** heat pump, with **ESPAltherma** (local register read —
> the primary detector signal) and the **Daikin Onecta** cloud gateway
> integration (the actuator + the optional Onecta-only monitoring path). It
> is not a generic multi-brand heat pump integration — another brand/setup
> would need equivalent entities substituted in (see "Either way, before
> it'll do anything useful" below), and the core short-cycle detector
> specifically depends on ESPAltherma's local inverter-frequency signal,
> which has no Onecta equivalent (see the benchmark section's note on why
> Onecta alone can't drive detection).

## Dependencies

This app doesn't do any Daikin communication itself — it only reads/writes
HA entities that these two integrations provide. Both must already be set up
in Home Assistant before this app can do anything:

- **[ESPAltherma](https://github.com/raomin/ESPAltherma)** ([swalsh11/ESPAltherma](https://github.com/swalsh11/ESPAltherma) fork,
  [swalsh11/ESPAltherma-Template](https://github.com/swalsh11/ESPAltherma-Template)
  for the HA sensor config) — ESP32/ESP8266 firmware reading the Altherma's
  local serial port, publishing `sensor.althermasensors` via MQTT discovery.
  Provides the compressor-frequency detector signal and (by default) the
  room-gap/outdoor-temp monitoring signals.
- **[daikin_onecta](https://github.com/jwillemsen/daikin_onecta)** (HACS
  custom integration, cloud) — provides `climate.altherma_leaving_water_offset`
  (the actuator), `sensor.altherma_gateway_ratelimit_remaining_day`, and the
  Onecta-sourced equivalents for the monitoring signals
  (`climate.altherma_room_temperature`, `sensor.altherma_climatecontrol_outdoor_temperature`)
  used when `input_boolean.asc_use_onecta_source` is on.

## Install

**Prerequisite:** a working Home Assistant instance with the
[AppDaemon add-on](https://github.com/hassio-addons/addon-appdaemon) already
installed and running (this is an AppDaemon app, not a native HA integration
you add via Settings → Devices & Services — AppDaemon is itself available as
an HA add-on/HACS integration if you don't already run it).

### Option A: HACS (recommended)

1. HACS → the three-dot menu (top right) → **Custom repositories**.
2. Add repository `https://github.com/swalsh11/heat-pump-anti-cycling`,
   category **AppDaemon**. (Or click the "Open in HACS" badge above.)
3. Find "Anti Short-Cycle Guardian" in HACS and click **Download**.
4. Add the `anti_short_cycle:` block below to your AppDaemon `apps.yaml`
   (full example in `apps.yaml.example` in this repo).
5. Restart the AppDaemon add-on.

### Option B: Manual

1. Copy the `apps/anti_short_cycle/` folder (both `.py` files) into your
   AppDaemon `apps/` directory.
2. Merge `apps.yaml.example`'s `anti_short_cycle:` block into your own
   `apps.yaml`.
3. Restart AppDaemon.

### Either way, before it'll do anything useful

Confirm your installation exposes equivalent entities:
- A sensor with `INV frequency 1 (rps)` and `I/U operation mode` attributes
  (ESPAltherma's HA auto-discovery sensor, typically `sensor.althermasensors`).
- A writable `climate.*` entity for the leaving-water/flow-temp offset (from
  a Daikin Onecta-backed gateway integration).
- Rename the `ALTHERMA_SENSOR` / `OFFSET_ENTITY` / `RATELIMIT_SENSOR`
  constants at the top of `anti_short_cycle.py` to match your entity IDs if
  they differ — this was built against a Daikin Altherma + ESPAltherma +
  Onecta setup; a different brand needs equivalent entities swapped in.

Then: watch the new `sensor.anti_short_cycle_guardian` entity and the
AppDaemon log for a while with `dry_run: true` (the default — it changes
nothing yet), tune per the backtest finding further down using
`tests/replay.py` against your own data, and only once you agree with what
it's been logging, set `dry_run: false`.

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

![Healthy run vs short-cycling, power, flow/return temp, and estimated COP, both verified single-regime](graphs/short_cycling_example.png)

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
the benchmark section below for how this app's approach compares to that
paper's own measured results.

## What you get

| Entity | What it's for |
|---|---|
| `sensor.anti_short_cycle_guardian` | Live status: short-run count in the current window, current offset, `dry_run` state, last decision + reason |

A full Lovelace view (status card, monitoring card, 7-day history graph) is
in [`lovelace/anti_cycling_view.yaml`](lovelace/anti_cycling_view.yaml) —
paste it as a new dashboard view (Settings → Dashboards → your dashboard →
"+ Add View" → "Edit in YAML"), or just the entities below for something
minimal:

```yaml
# minimal example Lovelace card
type: entities
title: Anti Short-Cycle Guardian
entities:
  - entity: sensor.anti_short_cycle_guardian
    name: Short runs (3h window)
  - type: attribute
    entity: sensor.anti_short_cycle_guardian
    attribute: current_offset
    name: Current offset
  - type: attribute
    entity: sensor.anti_short_cycle_guardian
    attribute: dry_run
    name: Dry run
  - type: attribute
    entity: sensor.anti_short_cycle_guardian
    attribute: note
    name: Last decision
```

### Early-warning monitoring (observation only, added 2026-11-29)

Two candidate *leading* indicators — signals that might predict a short run
is about to happen, rather than counting completed ones after the fact — are
now logged (not yet acted on) as extra attributes on
`sensor.anti_short_cycle_guardian`, each independently switchable so they can
be run for a trial period and reviewed before deciding whether either should
actually gate a decision:

| Attribute | Meaning | Switched by |
|---|---|---|
| `room_gap_c` / `room_gap_risk` | `room_temp - room_setpoint`; measured on this project's reference house at ~50% short-run share at/below setpoint, rising to ~75-85% once the room is 2°C+ above it (`room_gap_risk` flags ≥1.5°C) | `input_boolean.asc_monitor_room_gap` |
| `outdoor_temp_c` / `outdoor_temp_risk` | measured at 70-81% short-run share in the 8-16°C outdoor band vs ~30-40% below 5°C — the classic mild-weather ΔT-starvation signature | `input_boolean.asc_monitor_outdoor_temp` |
| `onecta_source` | which source the two signals above are currently reading from — `false` = ESPAltherma (default), `true` = Onecta | `input_boolean.asc_use_onecta_source` |

Create all three as ordinary `input_boolean` helpers (Settings → Devices &
Services → Helpers → "+ Add Helper" → Toggle) — name/entity ID them to match
the constants in `anti_short_cycle.py` (`ROOM_GAP_MONITOR_ENTITY` /
`OUTDOOR_MONITOR_ENTITY` / `ONECTA_SOURCE_ENTITY`) or edit those constants to
match whatever you create. Turn either monitor off to stop logging that
signal entirely (its `_risk` attribute goes `null`); neither one writes
anything or changes any decision yet — see the module docstring for the
reasoning.

**No ESPAltherma? Flip `asc_use_onecta_source` on** and these two signals
switch to reading `climate.altherma_room_temperature` (current_temperature +
temperature attrs) and `sensor.altherma_climatecontrol_outdoor_temperature`
instead — both come from the Onecta gateway integration alone. This doesn't
touch Onecta's daily call budget (reading HA's already-cached entity state
isn't an extra API call), but it's still only these two *monitoring* signals
that can run Onecta-only — the core short-cycle detector still needs
ESPAltherma's local inverter-frequency reading, which has no Onecta
equivalent (see the hardware/integration scope note up top).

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

![short-cycling backtest](graphs/short_cycling_backtest.png)
![offset over time](graphs/offset_over_time.png)

## Configuration (`apps.yaml.example`)

| Key | Default | Meaning |
|---|---|---|
| `dry_run` | `true` | Log/expose decisions only; never write the offset entity |
| `short_run_minutes` | `5` | Runs at or under this length count as "short" |
| `rolling_window_hours` | `3` | Window short runs are counted over |
| `short_run_threshold` | `4` | Short runs in the window before raising the offset |
| `step_c` | `1.0` | Offset change per adjustment |
| `max_offset_c` | `5.0` | Hard ceiling (entity itself usually allows more — kept conservative) |
| `min_offset_c` | `0.0` | Floor — won't push the curve below where it already is |
| `adjustment_cooldown_hours` | `24` | Minimum time between any two adjustments, either direction |
| `recovery_quiet_hours` | `24` | Quiet period required before stepping the offset back down — matches `adjustment_cooldown_hours` deliberately, see the code comment in `apps.yaml.example` |
| `ratelimit_floor` | `20` | Skip writes if the cloud gateway's daily call budget is below this |
| `pause_entity` | *(none)* | Optional `input_boolean` as a manual kill-switch |

## Live-adjustable setpoints (no restart needed)

Every value above, plus the two monitoring thresholds, can be changed **live**
from a dashboard — create a matching `input_number` helper (Settings → Devices
& Services → Helpers → "+ Add Helper" → Number) and the app picks up its
current value every tick, no AppDaemon restart required. `apps.yaml` is only
the fallback used when the matching helper doesn't exist.

| Setting | `input_number` entity | Unit |
|---|---|---|
| `short_run_minutes` | `input_number.asc_short_run_minutes` | minutes |
| `rolling_window_hours` | `input_number.asc_rolling_window_hours` | hours |
| `short_run_threshold` | `input_number.asc_short_run_threshold` | count |
| `step_c` | `input_number.asc_step_c` | °C |
| `max_offset_c` | `input_number.asc_max_offset_c` | °C |
| `min_offset_c` | `input_number.asc_min_offset_c` | °C |
| `adjustment_cooldown_hours` | `input_number.asc_adjustment_cooldown_hours` | hours |
| `recovery_quiet_hours` | `input_number.asc_recovery_quiet_hours` | hours |
| `ratelimit_floor` | `input_number.asc_ratelimit_floor` | count |
| room-gap risk threshold | `input_number.asc_room_gap_risk_c` | °C |
| outdoor risk band, low | `input_number.asc_outdoor_risk_low_c` | °C |
| outdoor risk band, high | `input_number.asc_outdoor_risk_high_c` | °C |

The "Advanced Configuration" card in
[`lovelace/anti_cycling_view.yaml`](lovelace/anti_cycling_view.yaml) gives
sliders for all twelve. **Watch out**: a newly-created `input_number` helper
in Home Assistant starts at its configured `min`, not any "initial" value you
set in storage — explicitly set each one to the value you actually want
(`input_number.set_value`) right after creating it, or the app will silently
run with whatever the helper's floor happens to be.

## Test / backtest it yourself

```bash
pip install -r requirements.txt
cd tests
python3 test_core.py                                    # synthetic unit tests
EMONCMS_KEY=<your emoncms readkey> python3 replay.py 2026-11-13 2026-11-22   # real-data backtest
```

Expects the same emoncms feed layout as a typical heat-pump-cycling logging
setup (`total_electric_Power`, `outdoor`, `DHW state`) — adjust the `FEEDS`
dict in `tests/replay.py` for a different feed layout, or swap in HA recorder
history if your installation retains attribute-level history for the
equivalent sensor (the reference HA instance this was built against does not
retain it for its ESPAltherma sensor, which is why the backtest uses emoncms
instead).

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

## References

- Domoney, L., Kinnane, O., Khan, S.A., O'Donovan, A., Colclough, S., Lennon,
  D., O'Sullivan, P. — *"Optimizing Residential Air Source Heat Pump
  Performance: Insights from Generation, Emission and Load Matching,"*
  Comfort at the Extremes 2024 (CATE 2024). The source of this project's core
  idea — see "Why" above.
- Green, R. — *"The Effects of Cycling on Heat Pump Performance,"* EA
  Technology for DECC, Project 46640, November 2012.
- Bagarella, G. et al. (2016) — compressor startup efficiency penalty, cited
  in Domoney et al. above.

## License

MIT — see [LICENSE](LICENSE).
