import sqlite3
from datetime import datetime, timedelta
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
    channel     INTEGER,                -- Wi-Fi only
    security    TEXT,                   -- Wi-Fi only: 'open', 'WPA2', 'WPA2 WPA3', ...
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
CREATE TABLE IF NOT EXISTS locations (
    id      INTEGER PRIMARY KEY,
    ts      TEXT NOT NULL UNIQUE,       -- local time, same format as sightings.ts
    lat     REAL NOT NULL,
    lon     REAL NOT NULL,
    acc     REAL,                       -- accuracy in metres
    speed   REAL                        -- metres per second
);
"""


# Columns added after the first version. Older databases get them added
# automatically, so you never have to delete survey.db to upgrade.
ADDED_COLUMNS = {
    "vendor": "TEXT",
    "addr_type": "TEXT",
    "channel": "INTEGER",
    "security": "TEXT",
}


def _migrate(conn):
    have = {row[1] for row in conn.execute("PRAGMA table_info(devices)")}
    for col, col_type in ADDED_COLUMNS.items():
        if col not in have:
            try:
                conn.execute(f"ALTER TABLE devices ADD COLUMN {col} {col_type}")
            except sqlite3.OperationalError:
                pass   # the other process (scanner/web) added it first
    conn.commit()


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def record(conn, kind, address, name, rssi, ts, vendor=None, addr_type=None,
           channel=None, security=None):
    conn.execute("""
        INSERT INTO devices (kind, address, name, vendor, addr_type, channel, security,
                             first_seen, last_seen)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(kind, address) DO UPDATE SET
            last_seen = excluded.last_seen,
            name      = COALESCE(excluded.name, devices.name),
            vendor    = COALESCE(excluded.vendor, devices.vendor),
            addr_type = COALESCE(excluded.addr_type, devices.addr_type),
            channel   = COALESCE(excluded.channel, devices.channel),
            security  = COALESCE(excluded.security, devices.security)
    """, (kind, address, name, vendor, addr_type, channel, security, ts, ts))

    device_id = conn.execute(
        "SELECT id FROM devices WHERE kind = ? AND address = ?", (kind, address)
    ).fetchone()[0]

    conn.execute(
        "INSERT INTO sightings (device_id, ts, rssi) VALUES (?, ?, ?)",
        (device_id, ts, rssi),
    )
    conn.commit()


def add_locations(conn, points):
    """points: list of (ts, lat, lon, acc, speed). Duplicates (re-sent batches) are ignored."""
    conn.executemany(
        "INSERT OR IGNORE INTO locations (ts, lat, lon, acc, speed) VALUES (?, ?, ?, ?, ?)", points
    )
    conn.commit()
    return len(points)


def latest_location(conn):
    return conn.execute(
        "SELECT ts, lat, lon, acc, speed FROM locations ORDER BY ts DESC LIMIT 1"
    ).fetchone()


def prune(conn, days):
    """Delete sightings (and devices) not seen in the last `days` days."""
    cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    sightings = conn.execute("DELETE FROM sightings WHERE ts < ?", (cutoff,)).rowcount
    devices = conn.execute("DELETE FROM devices WHERE last_seen < ?", (cutoff,)).rowcount
    conn.execute("DELETE FROM locations WHERE ts < ?", (cutoff,))
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")   # shrink the -wal file too
    return sightings, devices