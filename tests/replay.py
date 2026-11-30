"""Offline backtest of core.ShortCycleDetector against real emoncms history,
so the exact decision logic the live AppDaemon app uses can be validated
against a known cycling episode before it's ever allowed to touch the
real heat pump.

Data source: emoncms.org (same feeds as ~/heatpump-cycling/scripts/analyze.py
on the source machine: pw=total_electric_Power, od=outdoor, dhw=DHW state).
This mirrors the project's own documented split between a live detector
(ESPAltherma inverter Hz, local, no rate limit) and offline validation
(emoncms, cloud, long history) - see heat-pump-monitoring skill's
"Division of labour across tools".

Usage:
    EMONCMS_KEY=<readkey> python3 replay.py 2026-11-14 2026-11-20
    EMONCMS_KEY=<readkey> python3 replay.py 2026-11-14 2026-11-20 --threshold 150
    EMONCMS_KEY=<readkey> python3 replay.py 2026-11-14 2026-11-20 --sweep

Produces, in ../graphs/:
    short_cycling_backtest.png  - daily short-run count + detector decisions
    offset_over_time.png        - the leaving-water-offset the algorithm
                                   would have applied, overlaid on outdoor temp

TWO IMPORTANT LIMITATIONS of this backtest, both documented in REVIEW.md:

1. **It infers compressor-on from total electrical power, not inverter Hz.**
   The live detector reads `INV frequency 1 (rps) > 0` from ESPAltherma; this
   reads `total_electric_Power > --threshold`. These segment runs very
   differently, because sustained minimum-modulation running on the reference
   house draws only ~250-400 W. The original 500 W default therefore read
   genuine low-modulation running as "off" and manufactured phantom short
   cycles. Measured on 2026-11-30, the same day's data yields 2 short runs at
   150 W, 4 at 300 W and 17 at 500 W - the threshold dominates the result.
   The default here is now 150 W; use `--sweep` to see the sensitivity for
   any window before trusting a number from it.

2. **It cannot classify stop cause,** because the emoncms feeds carry no
   thermostat/demand signal. The live app refuses to act on an unclassified
   stop (`require_turndown_cause`, REVIEW.md finding 1); this backtest has to
   disable that check to produce any output at all. So its decisions are an
   upper bound on what the live app would do, never a prediction of it.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "anti_short_cycle"))
from core import ShortCycleDetector  # noqa: E402

FEEDS = {"pw": 489807, "od": 532720, "dhw": 532710}
# Was 500 W (analyze.py's original compressor-on proxy). Lowered to 150 W: at
# 500 W this reads minimum-modulation running as "off" and invents short cycles
# that never happened. See the module docstring and REVIEW.md finding 3.
POWER_ON_THRESHOLD_W = 150


def fetch_feed(feed_id: int, start: datetime, end: datetime, apikey: str):
    out = []
    t = start
    while t < end:
        t2 = min(t + timedelta(days=5), end)
        url = (
            "https://emoncms.org/feed/data.json?"
            f"id={feed_id}&start={int(t.timestamp() * 1000)}"
            f"&end={int(t2.timestamp() * 1000)}&interval=30&apikey={apikey}"
        )
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=60) as resp:
                    out += json.load(resp)
                break
            except Exception:
                if attempt == 3:
                    raise
        t = t2
    return out


def ffill(series):
    out = []
    last = None
    for t, v in series:
        if v is not None:
            last = v
        out.append(last)
    return out


def fetch_window(start_str: str, end_str: str, apikey: str):
    start = datetime.fromisoformat(start_str).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(end_str).replace(tzinfo=timezone.utc)
    return {
        "pw": fetch_feed(FEEDS["pw"], start, end, apikey),
        "od": ffill(fetch_feed(FEEDS["od"], start, end, apikey)),
        "dhw": ffill(fetch_feed(FEEDS["dhw"], start, end, apikey)),
    }


def run_backtest(start_str: str, end_str: str, apikey: str,
                 threshold_w: float = POWER_ON_THRESHOLD_W,
                 prefetched: dict | None = None):
    data = prefetched if prefetched is not None else fetch_window(start_str, end_str, apikey)
    pw, od, dhw = data["pw"], data["od"], data["dhw"]

    # require_turndown_cause is off because emoncms carries no thermostat or
    # demand signal - there is nothing here to classify a stop with. This makes
    # the backtest an upper bound on the live app's activity, not a prediction
    # of it. See limitation 2 in the module docstring.
    detector = ShortCycleDetector(require_turndown_cause=False)
    samples = []  # (datetime, short_count, offset) for plotting

    # The detector prunes its window as it goes, so `detector.runs` at the end
    # only describes the final few hours. Totals over the whole replay have to
    # be accumulated as runs are completed.
    totals = {"runs": 0, "short": 0}
    last_counted_end = None

    for i, (t_ms, watts) in enumerate(pw):
        now = datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc)
        outdoor = od[i] if i < len(od) else None
        mode = "DHW" if (i < len(dhw) and dhw[i]) else "Heating"
        on_signal = watts if (watts is not None and watts > threshold_w) else 0
        detector.on_freq_sample(now, on_signal, mode, outdoor)
        # A newly completed run is always the rightmost entry, and run ends are
        # strictly increasing, so comparing against the last end we tallied
        # counts each run exactly once regardless of pruning.
        if detector.runs:
            newest = detector.runs[-1]
            if last_counted_end is None or newest.end > last_counted_end:
                last_counted_end = newest.end
                totals["runs"] += 1
                totals["short"] += 1 if newest.is_short else 0
        samples.append((now, detector.short_count(), detector.offset))

    detector.replay_totals = totals
    return detector, samples


def make_plots(detector: ShortCycleDetector, samples, outdir: Path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    outdir.mkdir(parents=True, exist_ok=True)

    times = [s[0] for s in samples]
    short_counts = [s[1] for s in samples]
    offsets = [s[2] for s in samples]

    # --- Plot 1: short-run count over time + decision markers ---
    fig, ax = plt.subplots(figsize=(11, 4.5))
    ax.plot(times, short_counts, color="#C8553D", linewidth=1.2,
             label="short runs in rolling window")
    ax.axhline(detector.short_run_threshold, color="#555555", linestyle="--",
                linewidth=1, label=f"threshold ({detector.short_run_threshold})")

    for d in detector.decisions:
        color = "#1F6F54" if d.kind == "raise" else "#2E6F9E"
        marker = "^" if d.kind == "raise" else "v"
        ax.scatter([d.time], [d.short_count], color=color, marker=marker,
                    s=70, zorder=5,
                    label=f"{d.kind} offset to {d.to_offset}C" if d is detector.decisions[0] else None)

    ax.set_title("Short-cycling detector backtest")
    ax.set_ylabel("short runs in rolling window")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.legend(loc="upper left", fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(outdir / "short_cycling_backtest.png", dpi=150)
    plt.close(fig)

    # --- Plot 2: offset applied over time ---
    fig, ax = plt.subplots(figsize=(11, 4))
    ax.plot(times, offsets, color="#1F6F54", linewidth=1.5,
             label="leaving-water offset (C) the algorithm would apply")
    ax.set_title("Weather-comp curve offset the algorithm would have applied")
    ax.set_ylabel("offset (C)")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.legend(loc="upper left", fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(outdir / "offset_over_time.png", dpi=150)
    plt.close(fig)


SWEEP_THRESHOLDS = (100, 150, 200, 300, 500)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 1

    apikey = os.environ.get("EMONCMS_KEY")
    if not apikey:
        print("Set EMONCMS_KEY env var to your emoncms readkey.")
        return 1

    start_str, end_str = argv[1], argv[2]
    sweep = "--sweep" in argv
    threshold = POWER_ON_THRESHOLD_W
    if "--threshold" in argv:
        threshold = float(argv[argv.index("--threshold") + 1])

    data = fetch_window(start_str, end_str, apikey)

    if sweep:
        # Fetch once, replay many: the point of the sweep is to show how much
        # of the headline result is the threshold rather than the house.
        print(f"Threshold sensitivity, {start_str} to {end_str}")
        print(f"{'thr(W)':>7}  {'runs':>6}  {'short':>6}  {'short%':>7}  "
              f"{'decisions':>9}  {'final offset':>12}")
        for thr in SWEEP_THRESHOLDS:
            det, _ = run_backtest(start_str, end_str, apikey,
                                  threshold_w=thr, prefetched=data)
            t = det.replay_totals
            pct = (100.0 * t["short"] / t["runs"]) if t["runs"] else 0.0
            print(f"{thr:>7.0f}  {t['runs']:>6d}  {t['short']:>6d}  {pct:>6.1f}%  "
                  f"{len(det.decisions):>9d}  {det.offset:>11.1f}C")
        print("\nIf these rows disagree materially, the backtest is measuring "
              "the threshold, not the heat pump. See REVIEW.md finding 3.")
        return 0

    detector, samples = run_backtest(start_str, end_str, apikey,
                                     threshold_w=threshold, prefetched=data)

    print(f"Replayed {len(samples)} samples at a {threshold:.0f} W on-threshold, "
          f"{sum(1 for r in detector.runs if r.is_short)} short runs "
          f"currently in final window.")
    print("NOTE: stop-cause classification is disabled in this backtest "
          "(no thermostat signal in emoncms) - decisions below are an upper "
          "bound on live behaviour, not a prediction of it.")
    print(f"Decisions made: {len(detector.decisions)}")
    for d in detector.decisions:
        print(f"  {d.time.isoformat()}  {d.kind:5s}  "
              f"{d.from_offset}C -> {d.to_offset}C  ({d.reason})")

    make_plots(detector, samples, Path(__file__).resolve().parent.parent / "graphs")
    print("Graphs written to ../graphs/")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
