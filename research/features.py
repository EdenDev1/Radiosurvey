"""Feature extraction from a radiosurvey survey.db.

Turns each BLE device into a row of features we can classify or eyeball.
Everything here is derived only from what the device broadcast plus, where
GPS is present, how it moved relative to you. No device is connected to.
"""
import sqlite3
from datetime import datetime


def _dt(s):
    return datetime.fromisoformat(s)


def extract(db_path, kind="ble"):
    """Return a list of per-device feature dicts."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    have_gps = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='locations'"
    ).fetchone() is not None
    gps = []
    if have_gps:
        gps = [( _dt(r["ts"]), r["speed"]) for r in
               conn.execute("SELECT ts, speed FROM locations ORDER BY ts")]

    rows = []
    for d in conn.execute("SELECT * FROM devices WHERE kind=?", (kind,)):
        s = conn.execute(
            "SELECT ts, rssi FROM sightings WHERE device_id=? ORDER BY ts", (d["id"],)
        ).fetchall()
        if not s:
            continue
        times = [_dt(r["ts"]) for r in s]
        rssis = [r["rssi"] for r in s if r["rssi"] is not None]
        span = (times[-1] - times[0]).total_seconds()
        minutes = len({t.strftime("%Y%m%d%H%M") for t in times})

        # Was the car moving while we heard this device? (needs GPS)
        moving = None
        if gps:
            speeds = []
            gi = 0
            for t in times:
                while gi + 1 < len(gps) and gps[gi + 1][0] <= t:
                    gi += 1
                sp = gps[gi][1]
                if sp is not None:
                    speeds.append(sp)
            if speeds:
                moving = sum(1 for sp in speeds if sp > 2.0) / len(speeds)

        rows.append({
            "id": d["id"],
            "address": d["address"],
            "name": d["name"],
            "vendor": d["vendor"],
            "addr_type": d["addr_type"],
            "minutes_seen": minutes,
            "span_seconds": int(span),
            "sightings": len(s),
            "rssi_max": max(rssis) if rssis else None,
            "rssi_mean": round(sum(rssis) / len(rssis), 1) if rssis else None,
            "rssi_range": (max(rssis) - min(rssis)) if rssis else None,
            "has_name": d["name"] is not None,
            "is_fixed_addr": d["addr_type"] in ("public", "random-static"),
            # fraction of the time we heard it while the car was moving (0-1), or None
            "moving_fraction": round(moving, 2) if moving is not None else None,
        })
    conn.close()
    return rows
