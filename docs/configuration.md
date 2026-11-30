# Configuration

← back to [README](../README.md)

## Either way, before it'll do anything useful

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
nothing yet), tune per the [backtest finding](evidence.md) using
`tests/replay.py` against your own data, and only once you agree with what
it's been logging, set `dry_run: false`.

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
[`lovelace/anti_cycling_view.yaml`](../lovelace/anti_cycling_view.yaml) gives
sliders for all twelve. **Watch out**: a newly-created `input_number` helper
in Home Assistant starts at its configured `min`, not any "initial" value you
set in storage — explicitly set each one to the value you actually want
(`input_number.set_value`) right after creating it, or the app will silently
run with whatever the helper's floor happens to be.

## Early-warning monitoring (observation only, added 2026-11-29)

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
equivalent (see the hardware/integration scope note in the
[README](../README.md)).

## Lovelace view

A full Lovelace view (status card, monitoring card, 7-day history graph) is
in [`lovelace/anti_cycling_view.yaml`](../lovelace/anti_cycling_view.yaml) —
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
