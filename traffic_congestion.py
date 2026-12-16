"""
Traffic congestion collector: Surat vs Rajkot, using the Google Maps
Distance Matrix API (traffic-aware travel times).

This is the data-collection side of the project. Each run queries a set of
real road routes per city and records the current congestion to a local
SQLite database (traffic_data.db). The dashboard (dashboard.py) reads from
that same database.

    congestion_ratio = duration_in_traffic / duration - 1

    "duration" is Google's typical-conditions estimate, not a literal zero-traffic
    floor, so this can go negative when traffic is currently lighter than typical
    (e.g. late at night) as well as positive when it's heavier (e.g. evening peak):

    0%    -> right at Google's typical estimate for this road
    +50%  -> trip takes 1.5x as long as typical (heavier than usual)
    -25%  -> trip takes 3/4 as long as typical (lighter than usual)

Setup:
    1. In Google Cloud Console, enable the "Distance Matrix API" and billing,
       and create an API key.
    2. Set it for this terminal:
         PowerShell:  $env:GOOGLE_MAPS_API_KEY = "your-key-here"
       (or, for the scheduled task to use automatically, save the key into a
       file named api_key.txt in this folder — see traffic_api.py)
    3. pip install -r requirements.txt

Usage:
    python traffic_congestion.py snapshot
        Pulls current congestion once for every monitored route, prints a
        comparison table, saves it to traffic_data.db, and renders a bar
        chart (congestion_snapshot.png). This is the command the Windows
        Task Scheduler job should run repeatedly to build up 100 days of data.

    python traffic_congestion.py monitor --interval 300 --duration 3600
        Runs snapshot repeatedly from this terminal (useful for a quick test
        run); for 100 days of unattended collection, use Task Scheduler
        instead (see README instructions) since this requires the terminal
        to stay open the whole time.

    python traffic_congestion.py analyze
        Reads traffic_data.db and plots congestion trends over time per city
        (congestion_trend.png), plus summary stats. The dashboard (dashboard.py)
        gives a fuller, interactive version of this.
"""

import argparse
import sys
import time
from datetime import datetime, timezone

import requests

import db
from traffic_api import (
    assign_colors,
    fetch_route_traffic,
    get_api_key,
    load_cities,
)


def run_snapshot(api_key):
    timestamp = datetime.now(timezone.utc).isoformat()
    cities = load_cities()
    rows = []
    for city, cfg in cities.items():
        for label, origin, dest in cfg.get("routes", []):
            try:
                r = fetch_route_traffic(origin, dest, api_key)
            except (requests.RequestException, RuntimeError) as e:
                print(f"  [warn] {city} / {label}: request failed ({e})")
                continue
            rows.append(
                {
                    "timestamp": timestamp,
                    "city": city,
                    "route": label,
                    "kind": "route",
                    "distance_m": r["distance_m"],
                    "duration_s": r["duration_s"],
                    "duration_in_traffic_s": r["duration_in_traffic_s"],
                    "congestion_ratio": r["congestion_ratio"],
                }
            )

        for label, point_a, point_b in cfg.get("junctions", []):
            try:
                r = fetch_route_traffic(point_a, point_b, api_key)
            except (requests.RequestException, RuntimeError) as e:
                print(f"  [warn] {city} / {label} (junction): request failed ({e})")
                continue
            rows.append(
                {
                    "timestamp": timestamp,
                    "city": city,
                    "route": label,
                    "kind": "junction",
                    "distance_m": r["distance_m"],
                    "duration_s": r["duration_s"],
                    "duration_in_traffic_s": r["duration_in_traffic_s"],
                    "congestion_ratio": r["congestion_ratio"],
                }
            )

    if not rows:
        sys.exit("No data collected — check API key, billing, and network access.")

    print_table(rows)

    conn = db.get_connection()
    db.insert_readings(conn, rows)
    conn.close()
    print(f"\nSaved {len(rows)} rows to {db.DB_FILE}")

    plot_snapshot(rows)
    return rows


def print_table(rows):
    print(f"\n{'City':<8} {'Route':<34} {'Typical':>11} {'With traffic':>13} {'Congestion':>11}")
    for r in rows:
        pct = f"{r['congestion_ratio'] * 100:.0f}%" if r["congestion_ratio"] is not None else "n/a"
        print(
            f"{r['city']:<8} {r['route']:<34} "
            f"{r['duration_s'] / 60:>9.1f} min {r['duration_in_traffic_s'] / 60:>10.1f} min "
            f"{pct:>10}"
        )

    print("\nCity averages:")
    for city in sorted(set(r["city"] for r in rows)):
        city_rows = [r for r in rows if r["city"] == city and r["congestion_ratio"] is not None]
        if not city_rows:
            continue
        avg = sum(r["congestion_ratio"] for r in city_rows) / len(city_rows)
        print(f"  {city}: {avg * 100:.1f}% average congestion")


def plot_snapshot(rows):
    import matplotlib.pyplot as plt

    cities = sorted(set(r["city"] for r in rows))
    colors = assign_colors(cities)
    averages = []
    for city in cities:
        city_rows = [r for r in rows if r["city"] == city and r["congestion_ratio"] is not None]
        avg = sum(r["congestion_ratio"] for r in city_rows) / len(city_rows) if city_rows else 0
        averages.append(avg * 100)

    fig, ax = plt.subplots(figsize=(6, 4))
    bars = ax.bar(cities, averages, color=[colors[c] for c in cities])
    ax.set_ylabel("Average congestion (%)")
    ax.set_title("Traffic congestion snapshot")
    ax.set_ylim(0, max(100, max(averages) + 10))
    for bar, val in zip(bars, averages):
        ax.annotate(f"{val:.1f}%", (bar.get_x() + bar.get_width() / 2, val),
                     ha="center", va="bottom")
    fig.tight_layout()
    fig.savefig("congestion_snapshot.png", dpi=150)
    print("Saved chart to congestion_snapshot.png")


def run_monitor(api_key, interval, duration):
    end_time = time.time() + duration
    run_count = 0
    while time.time() < end_time:
        run_count += 1
        print(f"\n=== Snapshot #{run_count} — {datetime.now().isoformat(timespec='seconds')} ===")
        run_snapshot(api_key)
        remaining = end_time - time.time()
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))
    print(f"\nMonitoring complete: {run_count} snapshots collected.")


def run_analyze():
    import matplotlib.pyplot as plt

    df = db.load_dataframe()
    if df.empty:
        sys.exit(f"No data in {db.DB_FILE} yet. Run 'snapshot' first.")

    df = df.dropna(subset=["congestion_ratio"])

    summary = df.groupby("city")["congestion_ratio"].agg(["mean", "max", "min", "count"])
    summary["mean"] *= 100
    summary["max"] *= 100
    summary["min"] *= 100
    print("\nCongestion summary by city (%):")
    print(summary.rename(columns={"mean": "avg_%", "max": "max_%", "min": "min_%", "count": "samples"}))

    busiest = df.loc[df.groupby("city")["congestion_ratio"].idxmax()]
    print("\nMost congested route observed per city:")
    print(busiest[["city", "route", "timestamp", "congestion_ratio"]])

    trend = df.groupby(["timestamp", "city"])["congestion_ratio"].mean().unstack()
    if len(trend) > 1:
        colors = assign_colors(trend.columns)
        fig, ax = plt.subplots(figsize=(8, 4))
        trend.plot(ax=ax, marker="o", color=[colors[c] for c in trend.columns])
        ax.set_ylabel("Avg congestion ratio")
        ax.set_title("Congestion trend over time")
        fig.tight_layout()
        fig.savefig("congestion_trend.png", dpi=150)
        print("\nSaved trend chart to congestion_trend.png")
    else:
        print("\nOnly one timestamp logged so far — collect more snapshots to see a trend.")


def main():
    parser = argparse.ArgumentParser(description="Collect traffic congestion data for Surat and Rajkot via Google Maps Distance Matrix API.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("snapshot", help="Pull current congestion once, save to the database, and chart it.")

    p_monitor = sub.add_parser("monitor", help="Repeatedly poll and log congestion over time (keeps this terminal open).")
    p_monitor.add_argument("--interval", type=int, default=300, help="Seconds between polls (default 300).")
    p_monitor.add_argument("--duration", type=int, default=3600, help="Total seconds to run (default 3600).")

    sub.add_parser("analyze", help="Print summary stats and a trend chart from the database.")

    args = parser.parse_args()

    if args.command == "analyze":
        run_analyze()
        return

    api_key = get_api_key()
    if args.command == "snapshot":
        run_snapshot(api_key)
    elif args.command == "monitor":
        run_monitor(api_key, args.interval, args.duration)


if __name__ == "__main__":
    main()
