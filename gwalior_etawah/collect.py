"""Standalone traffic collector for the Gwalior-Etawah Highway project.

Kept fully separate from the Surat/Rajkot congestion tracker: its own config
(config.json) and its own database (traffic_data.db), both in this folder.
It only reuses traffic_api.py's Google Maps fetch helper and API key loading
from the parent project, as a shared utility — no data is shared.

Usage (run from the repo root, so api_key.txt / GOOGLE_MAPS_API_KEY resolve
the same way the main collector's does):
    python gwalior_etawah/collect.py
"""

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import traffic_api  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.json")
DB_FILE = os.path.join(HERE, "traffic_data.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    route TEXT NOT NULL,
    distance_m INTEGER,
    duration_s INTEGER,
    duration_in_traffic_s INTEGER,
    congestion_ratio REAL
);
CREATE INDEX IF NOT EXISTS idx_ge_readings_timestamp ON readings(timestamp);
"""


def load_config():
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def get_connection():
    conn = sqlite3.connect(DB_FILE)
    conn.executescript(SCHEMA)
    return conn


def run_snapshot(api_key):
    cfg = load_config()
    timestamp = datetime.now(timezone.utc).isoformat()
    rows = []
    for label, origin, dest in cfg.get("routes", []):
        try:
            r = traffic_api.fetch_route_traffic(origin, dest, api_key)
        except Exception as e:
            print(f"[warn] {label}: {e}")
            continue
        rows.append({
            "timestamp": timestamp,
            "route": label,
            "distance_m": r["distance_m"],
            "duration_s": r["duration_s"],
            "duration_in_traffic_s": r["duration_in_traffic_s"],
            "congestion_ratio": r["congestion_ratio"],
        })
        pct = f"{r['congestion_ratio'] * 100:.1f}%" if r["congestion_ratio"] is not None else "n/a"
        print(f"{label}: {r['distance_m'] / 1000:.1f} km, {r['duration_in_traffic_s'] / 60:.1f} min, {pct}")

    if not rows:
        sys.exit("No data collected — check API key, billing, and network access.")

    conn = get_connection()
    conn.executemany(
        """
        INSERT INTO readings (timestamp, route, distance_m, duration_s, duration_in_traffic_s, congestion_ratio)
        VALUES (:timestamp, :route, :distance_m, :duration_s, :duration_in_traffic_s, :congestion_ratio)
        """,
        rows,
    )
    conn.commit()
    conn.close()
    print(f"Saved {len(rows)} row(s) to {DB_FILE}")


if __name__ == "__main__":
    run_snapshot(traffic_api.get_api_key())
