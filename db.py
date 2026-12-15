"""SQLite storage for traffic congestion readings."""

import sqlite3
from zoneinfo import ZoneInfo

import pandas as pd

DB_FILE = "traffic_data.db"
IST = ZoneInfo("Asia/Kolkata")

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    city TEXT NOT NULL,
    route TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'route',
    distance_m INTEGER,
    duration_s INTEGER,
    duration_in_traffic_s INTEGER,
    congestion_ratio REAL
);
CREATE INDEX IF NOT EXISTS idx_readings_timestamp ON readings(timestamp);
CREATE INDEX IF NOT EXISTS idx_readings_city ON readings(city);
"""


def _migrate(conn):
    """One-time upgrade for databases created before the 'kind' column existed.
    Existing rows default to 'route'; any that match a junction in today's
    config get relabeled. New rows are stamped correctly at collection time
    from here on, so this backfill only ever runs once per database."""
    cols = [row[1] for row in conn.execute("PRAGMA table_info(readings)").fetchall()]
    if "kind" in cols:
        return
    conn.execute("ALTER TABLE readings ADD COLUMN kind TEXT NOT NULL DEFAULT 'route'")
    from traffic_api import load_cities

    for city, cfg in load_cities().items():
        for label, _point in cfg.get("junctions", []):
            conn.execute("UPDATE readings SET kind = 'junction' WHERE city = ? AND route = ?", (city, label))
    conn.commit()


def get_connection(db_path=DB_FILE):
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def insert_readings(conn, rows):
    conn.executemany(
        """
        INSERT INTO readings (timestamp, city, route, kind, distance_m, duration_s, duration_in_traffic_s, congestion_ratio)
        VALUES (:timestamp, :city, :route, :kind, :distance_m, :duration_s, :duration_in_traffic_s, :congestion_ratio)
        """,
        rows,
    )
    conn.commit()


def load_dataframe(db_path=DB_FILE):
    """Load all readings, with timestamps converted from stored UTC to IST for display/analysis."""
    conn = get_connection(db_path)
    df = pd.read_sql_query("SELECT * FROM readings ORDER BY timestamp", conn, parse_dates=["timestamp"])
    conn.close()
    if not df.empty:
        df["timestamp"] = df["timestamp"].dt.tz_convert(IST)
    return df
