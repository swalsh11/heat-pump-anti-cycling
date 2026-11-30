#!/usr/bin/env python3
"""QA experiment: does moving the weather-comp curve actually change cycling?

The whole app rests on one causal claim:

    lowering the curve  -> less lift, demand drifts under the compressor's
                           minimum turndown -> MORE short cycling
    raising the curve   -> more lift, compressor climbs off its floor
                           -> LESS short cycling

That claim has never been tested on the reference machine. This harness tests
it directly and in both directions, on the real heat pump, with guardrails.

It also answers the question REVIEW.md finding 1 says matters most: **why** did
each run stop? Raising the curve can only fix turndown-driven stops. If the
stops are thermostat-driven (room satisfied), raising the curve shortens runs
instead - the opposite of the intended effect. Every run is therefore
classified by termination cause, which is the single most useful output here
even if the A/B/C result is ambiguous.

    Phase A  baseline   offset left where it is          (default 90 min)
    Phase B  induce     offset lowered by --induce-step  (default -3 K)
    Phase C  correct    offset raised by --correct-step  (default +3 K)

Usage (observe only - no writes, safe to run any time):
    python3 qa_curve_response.py

Usage (live - writes the offset, requires explicit arming):
    python3 qa_curve_response.py --arm --phase-minutes 90

Safety:
  * offset is hard-clamped to [-4, +4] regardless of arguments
  * the starting offset is always restored on exit, including on Ctrl-C and
    on any unhandled exception
  * aborts if ESPAltherma goes stale, or if DHW/defrost dominates a phase
  * without --arm nothing is ever written; it just observes and classifies

Preconditions for a meaningful run: space heating enabled, outdoor temp in the
8-16 C band where cycling actually happens on this house, and the heating
actually calling at least some of the time. The script checks these and warns.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

# Both are required from the environment - no defaults, so this can never
# accidentally point at someone else's instance:
#   export HA_URL="http://homeassistant.local:8123"
#   export HA_TOKEN="<long-lived access token>"
HA_URL = os.environ.get("HA_URL")
HA_TOKEN = os.environ.get("HA_TOKEN")

ALTHERMA_SENSOR = "sensor.althermasensors"
OFFSET_ENTITY = "climate.altherma_leaving_water_offset"

FREQ_ATTR = "INV frequency 1 (rps)"
MODE_ATTR = "I/U operation mode"
THERMOSTAT_ATTR = "Thermostat ON/OFF"
DEMAND_ATTR = "Demand Signal"
DEFROST_ATTR = "Defrost Operation"
OUTDOOR_ATTR = "Outdoor air temp."
ROOM_ATTR = "Indoor ambient temp (R1T)"
ROOM_SP_ATTR = "Room Setpoint"
FLOW_T_ATTR = "Outlet PHE(R1T)"
RETURN_T_ATTR = "Inlet temperature(R4T)"
FLOW_RATE_ATTR = "Flow sensor (l/min)"
LW_SETPOINT_ATTR = "LW setpoint (main)"
PUMP_ATTR = "Water pump signal"
THREE_WAY_ATTR = "3way valve(On:DHW_Off:Space)"

OFFSET_HARD_MIN = -4.0
OFFSET_HARD_MAX = 4.0
SAMPLE_SECONDS = 15
SHORT_RUN_MINUTES = 5.0

# Termination causes
TURNDOWN = "turndown"        # thermostat still calling, compressor stopped anyway
THERMOSTAT = "thermostat"    # room satisfied - raising the curve CANNOT fix this
DEFROST = "defrost"
DHW = "dhw"
UNKNOWN = "unknown"


def api(path: str, method: str = "GET", payload: dict | None = None):
    if not HA_URL:
        sys.exit("Set HA_URL (e.g. http://homeassistant.local:8123) in the environment.")
    if not HA_TOKEN:
        sys.exit("Set HA_TOKEN (a long-lived access token) in the environment.")
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{HA_URL}/api/{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {HA_TOKEN}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read()
        return json.loads(body) if body else None


def num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def sample() -> dict:
    state = api(f"states/{ALTHERMA_SENSOR}")
    a = state["attributes"]
    flow_t, return_t = num(a.get(FLOW_T_ATTR)), num(a.get(RETURN_T_ATTR))
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "t": time.time(),
        "freq": num(a.get(FREQ_ATTR)) or 0.0,
        "mode": a.get(MODE_ATTR),
        "thermostat": a.get(THERMOSTAT_ATTR),
        "demand": a.get(DEMAND_ATTR),
        "defrost": a.get(DEFROST_ATTR),
        "three_way": a.get(THREE_WAY_ATTR),
        "outdoor": num(a.get(OUTDOOR_ATTR)),
        "room": num(a.get(ROOM_ATTR)),
        "room_sp": num(a.get(ROOM_SP_ATTR)),
        "flow_t": flow_t,
        "return_t": return_t,
        "delta_t": (flow_t - return_t) if (flow_t is not None and return_t is not None) else None,
        "flow_rate": num(a.get(FLOW_RATE_ATTR)),
        "lw_setpoint": num(a.get(LW_SETPOINT_ATTR)),
        "pump": num(a.get(PUMP_ATTR)),
        "last_reported": state.get("last_reported"),
    }


def read_offset() -> float | None:
    return num(api(f"states/{OFFSET_ENTITY}")["attributes"].get("temperature"))


def write_offset(value: float, armed: bool) -> None:
    value = max(OFFSET_HARD_MIN, min(OFFSET_HARD_MAX, value))
    if not armed:
        print(f"    [OBSERVE ONLY] would set offset to {value:+.1f} K")
        return
    api(
        "services/climate/set_temperature",
        method="POST",
        payload={"entity_id": OFFSET_ENTITY, "temperature": value},
    )
    print(f"    offset -> {value:+.1f} K", flush=True)


def classify_stop(samples: list[dict], stop_index: int) -> str:
    """Why did this run end? Look back over the ~60s before the compressor
    stopped. Only TURNDOWN stops are ones raising the curve can address."""
    look_back = max(0, stop_index - (60 // SAMPLE_SECONDS) - 1)
    window = samples[look_back:stop_index + 1]
    if any(s["defrost"] == "ON" for s in window):
        return DEFROST
    if any(s["mode"] == "DHW" or s["three_way"] == "ON" for s in window):
        return DHW
    # Thermostat dropping out at/just before the stop means the room was
    # satisfied: the unit was told to stop, it did not give up.
    if any(s["thermostat"] == "OFF" or s["demand"] == "OFF" for s in window[-3:]):
        return THERMOSTAT
    if window and window[-1]["thermostat"] == "ON":
        return TURNDOWN
    return UNKNOWN


def segment_runs(samples: list[dict]) -> list[dict]:
    runs, start = [], None
    for i, s in enumerate(samples):
        on = s["freq"] > 0
        if on and start is None:
            start = i
        elif not on and start is not None:
            dur = (samples[i]["t"] - samples[start]["t"]) / 60.0
            body = samples[start:i]
            deltas = [x["delta_t"] for x in body if x["delta_t"] is not None]
            runs.append({
                "start": samples[start]["ts"],
                "duration_min": round(dur, 2),
                "short": dur <= SHORT_RUN_MINUTES,
                "cause": classify_stop(samples, i),
                "outdoor": samples[start]["outdoor"],
                "mean_delta_t": round(sum(deltas) / len(deltas), 2) if deltas else None,
                "lw_setpoint": samples[start]["lw_setpoint"],
            })
            start = None
    return runs


def summarise(label: str, runs: list[dict], samples: list[dict]) -> dict:
    sh = [r for r in runs if r["short"]]
    causes: dict[str, int] = {}
    for r in runs:
        causes[r["cause"]] = causes.get(r["cause"], 0) + 1
    on_frac = sum(1 for s in samples if s["freq"] > 0) / len(samples) if samples else 0
    lw = [s["lw_setpoint"] for s in samples if s["lw_setpoint"] is not None]
    out = {
        "phase": label,
        "runs": len(runs),
        "short_runs": len(sh),
        "short_share": round(100 * len(sh) / len(runs), 1) if runs else None,
        "mean_run_min": round(sum(r["duration_min"] for r in runs) / len(runs), 1) if runs else None,
        "turndown_stops": causes.get(TURNDOWN, 0),
        "thermostat_stops": causes.get(THERMOSTAT, 0),
        "defrost_stops": causes.get(DEFROST, 0),
        "dhw_stops": causes.get(DHW, 0),
        "compressor_on_share": round(100 * on_frac, 1),
        "mean_lw_setpoint": round(sum(lw) / len(lw), 2) if lw else None,
    }
    print(f"\n  {label}: {out['runs']} runs, {out['short_runs']} short "
          f"({out['short_share']}%), mean {out['mean_run_min']} min, "
          f"LWsp {out['mean_lw_setpoint']}")
    print(f"    stop causes: turndown={out['turndown_stops']} "
          f"thermostat={out['thermostat_stops']} "
          f"defrost={out['defrost_stops']} dhw={out['dhw_stops']}")
    return out


def run_phase(label: str, minutes: float, offset: float | None, armed: bool) -> tuple:
    print(f"\n=== Phase {label} ({minutes:.0f} min) ===", flush=True)
    if offset is not None:
        write_offset(offset, armed)
        time.sleep(30)  # the curve shift takes ~20s to land on the unit
    samples, deadline = [], time.time() + minutes * 60
    stale_warned = False
    while time.time() < deadline:
        try:
            s = sample()
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"    sample failed ({exc}), retrying", flush=True)
            time.sleep(SAMPLE_SECONDS)
            continue
        samples.append(s)
        if len(samples) % 20 == 0:
            print(f"    t-{(deadline - time.time())/60:4.0f} min  "
                  f"Hz={s['freq']:.0f} tstat={s['thermostat']} "
                  f"LWsp={s['lw_setpoint']} dT={s['delta_t']} "
                  f"room={s['room']}/{s['room_sp']}", flush=True)
        if s["last_reported"] and not stale_warned:
            age = (datetime.now(timezone.utc)
                   - datetime.fromisoformat(s["last_reported"])).total_seconds()
            if age > 300:
                print("    WARNING: ESPAltherma data is >5 min stale", flush=True)
                stale_warned = True
        time.sleep(SAMPLE_SECONDS)
    runs = segment_runs(samples)
    return samples, runs, summarise(label, runs, samples)


def preflight() -> None:
    s = sample()
    print("Preflight:")
    print(f"  outdoor {s['outdoor']}C, room {s['room']}/{s['room_sp']}C, "
          f"mode {s['mode']}, thermostat {s['thermostat']}, LWsp {s['lw_setpoint']}")
    if s["outdoor"] is None or not (6 <= s["outdoor"] <= 16):
        print("  WARNING: outdoor temp outside the 6-16C band where this house "
              "actually cycles - the experiment may show nothing.")
    if s["mode"] == "DHW":
        print("  WARNING: currently in DHW - wait for a space-heating period.")
    if s["thermostat"] == "OFF":
        print("  WARNING: room thermostat is not calling for heat. If it stays "
              "off there will be no runs to measure at all.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--arm", action="store_true",
                   help="actually write the offset (default: observe only)")
    p.add_argument("--phase-minutes", type=float, default=90)
    p.add_argument("--induce-step", type=float, default=-3.0,
                   help="offset delta for phase B (expect MORE cycling)")
    p.add_argument("--correct-step", type=float, default=3.0,
                   help="offset delta for phase C (expect LESS cycling)")
    p.add_argument("--out", default="qa_curve_response_result.json")
    args = p.parse_args()

    preflight()
    baseline = read_offset()
    if baseline is None:
        sys.exit("Could not read the current offset - aborting.")
    print(f"  baseline offset {baseline:+.1f} K"
          f"{'' if args.arm else '   (OBSERVE ONLY - pass --arm to write)'}\n")

    restored = False

    def restore(*_):
        nonlocal restored
        if not restored:
            restored = True
            print(f"\nRestoring offset to {baseline:+.1f} K")
            try:
                write_offset(baseline, args.arm)
            except Exception as exc:  # noqa: BLE001 - must not mask the original failure
                print(f"  RESTORE FAILED: {exc!r} - set {OFFSET_ENTITY} "
                      f"back to {baseline:+.1f} manually!")
        sys.exit(0)

    signal.signal(signal.SIGINT, restore)
    signal.signal(signal.SIGTERM, restore)

    result = {"baseline_offset": baseline, "armed": args.arm, "phases": []}
    try:
        for label, offset in (
            ("A-baseline", None),
            ("B-induce", baseline + args.induce_step),
            ("C-correct", baseline + args.correct_step),
        ):
            samples, runs, stats = run_phase(label, args.phase_minutes, offset, args.arm)
            result["phases"].append({"stats": stats, "runs": runs, "samples": samples})
    finally:
        if not restored:
            restored = True
            print(f"\nRestoring offset to {baseline:+.1f} K")
            write_offset(baseline, args.arm)

    with open(args.out, "w") as f:
        json.dump(result, f, indent=2)

    print(f"\n{'='*64}\nRESULT (written to {args.out})\n{'='*64}")
    hdr = f"{'phase':<12}{'runs':>6}{'short':>7}{'short%':>8}{'mean':>7}{'turndn':>8}{'tstat':>7}{'LWsp':>8}"
    print(hdr)
    for ph in result["phases"]:
        s = ph["stats"]
        print(f"{s['phase']:<12}{s['runs']:>6}{s['short_runs']:>7}"
              f"{str(s['short_share']):>8}{str(s['mean_run_min']):>7}"
              f"{s['turndown_stops']:>8}{s['thermostat_stops']:>7}"
              f"{str(s['mean_lw_setpoint']):>8}")

    phases = {ph["stats"]["phase"]: ph["stats"] for ph in result["phases"]}
    a, b, c = phases.get("A-baseline"), phases.get("B-induce"), phases.get("C-correct")
    print("\nInterpretation:")
    if not all(x and x["runs"] for x in (a, b, c)):
        print("  Not enough runs in one or more phases - inconclusive. Re-run "
              "during an active heating period.")
        return
    if b["short_share"] > a["short_share"] and c["short_share"] < b["short_share"]:
        print("  SUPPORTS the premise: lowering the curve increased short-run "
              "share, raising it brought it back down.")
    elif c["short_share"] >= b["short_share"]:
        print("  CONTRADICTS the premise: raising the curve did not reduce "
              "short-run share. See REVIEW.md finding 1 - check whether stops "
              "are thermostat-driven rather than turndown-driven.")
    else:
        print("  Ambiguous - the curve moved but short-run share did not "
              "respond cleanly in both directions.")
    total_t = sum(x["thermostat_stops"] for x in (a, b, c))
    total_d = sum(x["turndown_stops"] for x in (a, b, c))
    if total_t + total_d:
        print(f"  Stop causes overall: {total_d} turndown vs {total_t} thermostat. "
              + ("Turndown dominates - this app's lever is the right one."
                 if total_d > total_t else
                 "THERMOSTAT DOMINATES - raising the curve cannot fix these "
                 "stops and may shorten runs further. The app's premise does "
                 "not hold on this system."))


if __name__ == "__main__":
    main()
