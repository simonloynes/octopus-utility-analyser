"""SQLite database schema and connection helpers for Octopus Energy data."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).parent / "octopus.db"

METER_TYPES = ("electricity_import", "electricity_export", "gas_import")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS readings (
    meter_type TEXT NOT NULL CHECK (meter_type IN ('electricity_import', 'electricity_export', 'gas_import')),
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    local_date TEXT NOT NULL,
    local_time TEXT NOT NULL,
    consumption_kwh REAL NOT NULL,
    estimated_cost_p REAL,
    standing_charge_p REAL,
    PRIMARY KEY (meter_type, start_ts)
);

CREATE INDEX IF NOT EXISTS idx_readings_date_meter
    ON readings (local_date, meter_type);

CREATE TABLE IF NOT EXISTS day_flags (
    date TEXT PRIMARY KEY,
    ev_charged INTEGER NOT NULL DEFAULT 0 CHECK (ev_charged IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    meter_type TEXT NOT NULL,
    rows_processed INTEGER NOT NULL,
    min_start TEXT,
    max_end TEXT,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tariffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_type TEXT NOT NULL DEFAULT 'electricity_import' CHECK (meter_type IN ('electricity_import', 'electricity_export', 'gas_import')),
    name TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT,
    note TEXT NOT NULL DEFAULT ''
);
"""

DEFAULT_SETTINGS = {
    "ev_window_start": "00:30",
    "ev_window_end": "05:30",
    "ev_amps": "7",
    "ev_volts": "230",
    "ev_method": "baseline_capped",
}


def get_db_path() -> Path:
    """Return the configured SQLite database path."""
    env_path = os.environ.get("OCTOPUS_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with row factory and WAL mode enabled."""
    path = db_path or get_db_path()
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(db_path: Path | None = None) -> None:
    """Initialize database tables and indexes if they do not exist."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(tariffs)").fetchall()}
        if "meter_type" not in cols:
            conn.execute(
                "ALTER TABLE tariffs ADD COLUMN meter_type TEXT NOT NULL DEFAULT 'electricity_import'"
            )
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        conn.commit()
    finally:
        conn.close()
