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

Produces, in ../graphs/:
    short_cycling_backtest.png  - daily short-run count + detector decisions
    offset_over_time.png        - the leaving-water-offset the algorithm
                                   would have applied, overlaid on outdoor temp
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps" / "anti_short_cycle"))
from core import ShortCycleDetector  # noqa: E402

FEEDS = {"pw": 489807, "od": 532720, "dhw": 532710}
POWER_ON_THRESHOLD_W = 500  # matches analyze.py's existing compressor-on proxy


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


def run_backtest(start_str: str, end_str: str, apikey: str):
    start = datetime.fromisoformat(start_str).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(end_str).replace(tzinfo=timezone.utc)

    pw = fetch_feed(FEEDS["pw"], start, end, apikey)
    od = ffill(fetch_feed(FEEDS["od"], start, end, apikey))
    dhw = ffill(fetch_feed(FEEDS["dhw"], start, end, apikey))

    detector = ShortCycleDetector()
    samples = []  # (datetime, short_count, offset) for plotting

    for i, (t_ms, watts) in enumerate(pw):
        now = datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc)
        outdoor = od[i] if i < len(od) else None
        mode = "DHW" if (i < len(dhw) and dhw[i]) else "Heating"
        on_signal = watts if (watts is not None and watts > POWER_ON_THRESHOLD_W) else 0
        detector.on_freq_sample(now, on_signal, mode, outdoor)
        samples.append((now, detector.short_count(), detector.offset))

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


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    apikey = os.environ.get("EMONCMS_KEY")
    if not apikey:
        print("Set EMONCMS_KEY env var to your emoncms readkey.")
        sys.exit(1)

    detector, samples = run_backtest(sys.argv[1], sys.argv[2], apikey)

    print(f"Replayed {len(samples)} samples, "
          f"{sum(1 for r in detector.runs if r.is_short)} short runs "
          f"currently in final window.")
    print(f"Decisions made: {len(detector.decisions)}")
    for d in detector.decisions:
        print(f"  {d.time.isoformat()}  {d.kind:5s}  "
              f"{d.from_offset}C -> {d.to_offset}C  ({d.reason})")

    make_plots(detector, samples, Path(__file__).resolve().parent.parent / "graphs")
    print("Graphs written to ../graphs/")
