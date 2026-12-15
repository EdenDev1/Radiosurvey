import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "survey.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,          -- 'ble' or 'wifi'
    address     TEXT NOT NULL,
    name        TEXT,
    vendor      TEXT,
    addr_type   TEXT,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    UNIQUE(kind, address)
);
CREATE TABLE IF NOT EXISTS sightings (
    id         INTEGER PRIMARY KEY,
    device_id  INTEGER NOT NULL REFERENCES devices(id),
    ts         TEXT NOT NULL,
    rssi       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_sightings_ts ON sightings(ts);
CREATE INDEX IF NOT EXISTS idx_sightings_device ON sightings(device_id, ts);
"""


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def record(conn, kind, address, name, rssi, ts, vendor=None, addr_type=None):
    conn.execute("""
        INSERT INTO devices (kind, address, name, vendor, addr_type, first_seen, last_seen)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(kind, address) DO UPDATE SET
            last_seen = excluded.last_seen,
            name      = COALESCE(excluded.name, devices.name),
            vendor    = COALESCE(excluded.vendor, devices.vendor),
            addr_type = COALESCE(excluded.addr_type, devices.addr_type)
    """, (kind, address, name, vendor, addr_type, ts, ts))

    device_id = conn.execute(
        "SELECT id FROM devices WHERE kind = ? AND address = ?", (kind, address)
    ).fetchone()[0]

    conn.execute(
        "INSERT INTO sightings (device_id, ts, rssi) VALUES (?, ?, ?)",
        (device_id, ts, rssi),
    )
    conn.commit()