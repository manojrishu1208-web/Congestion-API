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
    distance_m INTEGER,
    duration_s INTEGER,
    duration_in_traffic_s INTEGER,
    congestion_ratio REAL
);
CREATE INDEX IF NOT EXISTS idx_readings_timestamp ON readings(timestamp);
CREATE INDEX IF NOT EXISTS idx_readings_city ON readings(city);
"""


def get_connection(db_path=DB_FILE):
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    return conn


def insert_readings(conn, rows):
    conn.executemany(
        """
        INSERT INTO readings (timestamp, city, route, distance_m, duration_s, duration_in_traffic_s, congestion_ratio)
        VALUES (:timestamp, :city, :route, :distance_m, :duration_s, :duration_in_traffic_s, :congestion_ratio)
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
