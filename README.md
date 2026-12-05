# 🛡️ Anti Short-Cycle Guardian

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Status: alpha](https://img.shields.io/badge/status-alpha-orange.svg)](#)
[![Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg)](https://www.home-assistant.io/integrations/marketplace/)




**This is a [Home Assistant](https://www.home-assistant.io/) integration** — specifically an
Home Assistant custom integration, installable from the built-in [Marketplace](https://www.home-assistant.io/integrations/marketplace/).
It watches a Daikin Altherma heat pump for short-cycling live and nudges the weather-compensation
curve (leaving-water offset) to stop it — automatically, in safe, bounded, rate-limited steps.
## Related projects

- **[heat-pump-foresight](https://github.com/swalsh11/heat-pump-foresight)** — the
  predictive successor (**planning stage, no code yet**). Rather than reacting to cycling
  after it happens, it schedules heating and hot water 24–48 h ahead from a measured
  thermal model plus weather and price forecasts. It exists because measuring this house
  for the review below showed scheduling has more leverage than curve-nudging: see
  [finding 14](REVIEW.md) and [docs/house-model.md](docs/house-model.md). Its
  [docs/calibration.md](https://github.com/swalsh11/heat-pump-foresight/blob/main/docs/calibration.md)
  holds the probe-bias correction **both** projects depend on.
- **[heat-pump-design-skill](https://github.com/swalsh11/heat-pump-design-skill)** — see its
  `heat-pump-design` folder for the ΔT-starvation mechanism this automates a fix for, and
  `heat-pump-monitoring` for the manual diagnosis method this app runs live instead of by hand.

> **Hardware/integration scope**: built and tested specifically against a **Daikin Altherma** heat
> pump, with **ESPAltherma** (local register read — the primary detector signal) and the **Daikin
> Onecta** cloud gateway integration (the actuator + the optional Onecta-only monitoring path). It
> is not a generic multi-brand heat pump integration — another brand/setup would need equivalent
> entities substituted in (see ["Either way, before it'll do anything useful"](docs/configuration.md#either-way-before-itll-do-anything-useful)),
> and the core short-cycle detector specifically depends on ESPAltherma's local inverter-frequency
> signal, which has no Onecta equivalent (see [the benchmark section](docs/evidence.md)'s note on
> why Onecta alone can't drive detection).

> ## ⚠️ Status: alpha (v1.5.0-alpha.1) — not production ready
>
> This is an alpha release of an active research project. It installs and runs as a Home Assistant
> integration, defaults to `dry_run` (it only logs what it would do) and is tested on a single installation
> while open design questions are settled. Expect breaking changes between alpha releases. **[REVIEW.md](REVIEW.md) documents known gaps.**
> The headline ones, as of 2026-11-30:
>
> - **The core causal claim is still untested on hardware.** Stop causes are
>   now classified (thermostat vs turndown) and the app refuses to act on an
>   unclassified stop, but the live A/B/C experiment has not yet run on a day
>   cold enough to produce heating demand.
> - **The app does not own its actuator** — the reference installation's own
>   Onecta setback schedule writes the same offset ~4×/day, and that setback
>   turns out to *reduce* cycling, so it should be worked with, not replaced.
>   Coexistence logic (baseline + nudge, back-off around setbacks) is now
>   implemented and simulation-tested, but **not yet run against the real
>   schedule** — see [finding 2c](REVIEW.md).
> - **The reference house is 2.6× oversized** (97 W/K measured against a 6 kW
>   unit), which bounds how much any control strategy can achieve. See
>   [the thermal model](docs/house-model.md).
>
> Do not deploy this expecting it to work yet.

## What it does

Short-cycling on a modulating heat pump is almost always heat demand falling below the compressor's
minimum turndown, not a fault. The practical fix is to raise the flow temperature a little at the
affected outdoor temperatures, which raises the compressor's required lift and pushes it away from
its minimum-Hz floor. This app detects the problem live and applies that fix in small, safe,
reversible steps, instead of a human watching logs for days and manually nudging a curve. It
deliberately does **not** touch the room setpoint — see [How it works](docs/how-it-works.md) for the
mechanism and the measured ΔT/COP evidence.

## Dependencies

This app doesn't do any Daikin communication itself — it only reads/writes HA entities that these
two integrations provide. Both must already be set up in Home Assistant before this app can do
anything:

- **[ESPAltherma](https://github.com/raomin/ESPAltherma)** ([swalsh11/ESPAltherma](https://github.com/swalsh11/ESPAltherma) fork, [swalsh11/ESPAltherma-Template](https://github.com/swalsh11/ESPAltherma-Template)
  for the HA sensor config) — ESP32/ESP8266 firmware reading the Altherma's local serial port,
  publishing `sensor.althermasensors` via MQTT discovery. Provides the compressor-frequency detector
  signal and (by default) the room-gap/outdoor-temp monitoring signals.
- **[daikin_onecta](https://github.com/jwillemsen/daikin_onecta)** (HACS custom integration, cloud) —
  provides `climate.altherma_leaving_water_offset` (the actuator),
  `sensor.altherma_gateway_ratelimit_remaining_day`, and the Onecta-sourced equivalents for the
  monitoring signals (`climate.altherma_room_temperature`,
  `sensor.altherma_climatecontrol_outdoor_temperature`) used when
  the *Read monitors from Onecta* option is on.

## Install

Requires Home Assistant 2026.11 or newer (built-in Marketplace). It was an AppDaemon app up to v0.3; the
Marketplace does not install apps, so it is now a custom integration and no longer needs AppDaemon.

1. Settings → Marketplace → **Add from link**, enter `swalsh11/heat-pump-guardian`, then **Install** and restart Home Assistant.
2. Settings → Devices & services → **Add integration** → *Anti Short-Cycle Guardian*. Confirm the three entities
   (ESPAltherma sensor, leaving-water-offset climate entity, Onecta rate-limit sensor).
3. It starts in **dry run**: it only logs and reports what it would do. Turn dry run off in the integration's
   **Configure** options once you have watched it through a few real cycling episodes. Every threshold is also
   editable there (the old `apps.yaml` and `input_number` helpers are gone).

## Turndown margin (observation only)

The guardian also publishes whether the compressor can match the house's heat demand right now, as attributes on
`sensor.anti_short_cycle_guardian`: `expected_demand_kw` (heat loss x (room - outdoor) - useful gains),
`turndown_margin_kw` (demand minus the compressor's minimum output; negative means it must cycle), `expected_min_duty`
(the share of time it must run at minimum) and `turndown_outdoor_c` (the outdoor temperature above which cycling is
unavoidable). The heat loss comes from the [Heat Pump Foresight](https://github.com/swalsh11/heat-pump-foresight)
estimator sensor when it exists (a starting value of 200 W/K that is refined from your data, after the method in the
Protons for Breakfast posts on the heat transfer coefficient), and from the starting value otherwise; the gains come from the
[Useful Gains](https://github.com/swalsh11/ha-useful-gains) sensor or a default. It does not influence any decision.

## What you get

| Entity | What it's for |
|---|---|
| `sensor.anti_short_cycle_guardian` | Live status: short-run count in the current window, current offset, `dry_run` state, last decision + reason |

Plus a full Lovelace view and live `input_number` setpoints — see [Configuration](docs/configuration.md).

## Documentation

- **[How it works](docs/how-it-works.md)** — the mechanism, the reference house's ΔT/COP traces, the detector/live-wiring/replay design, and the safety bounds.
- **[Field notes: curve, setback and modulation](docs/field-notes-curve-and-setback.md)** — measured effect of a lower curve, shallow vs deep setback and the Madoka offset on short cycling (Nov 2026).
- **[Design performance curve](docs/design-performance.md)** — the unit's manufacturer capacity/COP curve (ecodesign data) and how the installed unit measures against it.
- **[Configuration](docs/configuration.md)** — setup prerequisites, every `apps.yaml` key, the live-adjustable `input_number` setpoints, early-warning monitoring, and the Lovelace view.
- **[Three heat pumps, one house](docs/three-heat-pumps.md)** — the reference installation has run a 9 kW, a 4.3 kW and the current 6 kW since monitoring began, making it a natural experiment on oversizing. Load-matched comparison, and why any multi-era analysis here is suspect.
- **[The reference house: measured thermal model](docs/house-model.md)** — the measured heat loss coefficient, time constant and oversize factor, what they imply about how much cycling any control strategy can fix, and whether the setback earns its keep.
- **[Evidence and benchmarks](docs/evidence.md)** — how this compares to other anti-cycling approaches, the backtest result, and references.
- **[Testing](docs/testing.md)** — unit tests, the emoncms backtest, and the guarded live A/B/C curve-response QA experiment.
- **[REVIEW.md](REVIEW.md)** — a critical review of this project's assumptions and known gaps, written to find holes rather than validate.

## License

MIT — see [LICENSE](LICENSE).
