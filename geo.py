"""Phone GPS -> locations table, and building map data from it.

The iPhone (running Overland or OwnTracks) POSTs its location to the Pi.
Sightings are matched to the nearest GPS point by time, so batches that
arrive late (e.g. after the phone was offline) still line up correctly.
"""
import bisect
import math
from collections import defaultdict
from datetime import datetime, timezone

MAX_GAP_SECONDS = 45      # a sighting only gets a location if a GPS fix is this close in time
MAX_TRACK_POINTS = 4000   # downsample long tracks so the map stays fast


def _local_iso(dt):
    # Store everything in the Pi's local time, same as the sightings table
    return dt.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")


def _valid(lat, lon):
    return -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0)


def parse_payload(body):
    """Return a list of (ts, lat, lon, accuracy_m, speed_mps) from an Overland or OwnTracks POST."""
    points = []

    # Overland: {"locations": [GeoJSON Feature, ...]}
    if isinstance(body, dict) and isinstance(body.get("locations"), list):
        for feature in body["locations"]:
            try:
                lon, lat = (float(v) for v in feature["geometry"]["coordinates"][:2])
                props = feature.get("properties") or {}
                ts = datetime.fromisoformat(str(props["timestamp"]).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                acc = props.get("horizontal_accuracy")
                speed = props.get("speed")
                speed = float(speed) if speed is not None and float(speed) >= 0 else None
            except (KeyError, TypeError, ValueError):
                continue
            if _valid(lat, lon):
                points.append((_local_iso(ts), lat, lon, acc, speed))

    # OwnTracks: {"_type": "location", "lat": .., "lon": .., "tst": epoch, ...}
    elif isinstance(body, dict) and body.get("_type") == "location":
        try:
            lat, lon = float(body["lat"]), float(body["lon"])
            ts = datetime.fromtimestamp(int(body["tst"]), timezone.utc)
            vel = body.get("vel")                       # km/h
            speed = float(vel) / 3.6 if vel is not None else None
            if _valid(lat, lon):
                points.append((_local_iso(ts), lat, lon, body.get("acc"), speed))
        except (KeyError, TypeError, ValueError):
            pass

    return points


def haversine_m(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(h))


def build_map(conn, since, mask):
    """Route coloured by how busy each minute was, plus estimated Wi-Fi AP positions."""
    locs = conn.execute(
        "SELECT ts, lat, lon, acc, speed FROM locations WHERE ts >= ? ORDER BY ts", (since,)
    ).fetchall()
    if not locs:
        return {"track": [], "aps": [], "summary": None}

    times = [datetime.fromisoformat(r[0]) for r in locs]

    def nearest(t):
        i = bisect.bisect_left(times, t)
        best = None
        for j in (i - 1, i):
            if 0 <= j < len(times):
                gap = abs((times[j] - t).total_seconds())
                if gap <= MAX_GAP_SECONDS and (best is None or gap < best[1]):
                    best = (j, gap)
        return best[0] if best else None

    per_minute = defaultdict(lambda: {"ble": set(), "wifi": set()})
    ap_obs = defaultdict(list)
    ap_meta = {}
    located = set()

    rows = conn.execute("""
        SELECT s.ts, s.device_id, s.rssi, d.kind, d.address, d.name, d.vendor, d.channel, d.security
        FROM sightings s JOIN devices d ON d.id = s.device_id
        WHERE s.ts >= ?""", (since,))
    for ts, dev, rssi, kind, address, name, vendor, channel, security in rows:
        i = nearest(datetime.fromisoformat(ts))
        if i is None:
            continue
        located.add(dev)
        per_minute[ts[:16]][kind].add(dev)
        if kind == "wifi":
            ap_obs[dev].append((rssi if rssi is not None else -100, locs[i][1], locs[i][2]))
            ap_meta[dev] = (address, name, vendor, channel, security)

    # Track: every GPS point, tagged with how many devices were heard that minute
    step = max(1, len(locs) // MAX_TRACK_POINTS)
    track = []
    for r in locs[::step]:
        m = per_minute.get(r[0][:16])
        track.append({
            "lat": round(r[1], 6), "lon": round(r[2], 6), "t": r[0][11:19],
            "ble": len(m["ble"]) if m else 0, "wifi": len(m["wifi"]) if m else 0,
        })

    # Each AP's position = weighted centre of the 5 places it was heard loudest
    aps = []
    for dev, obs in ap_obs.items():
        top = sorted(obs, reverse=True)[:5]
        weights = [max(1, rssi + 100) ** 2 for rssi, _, _ in top]
        total = sum(weights)
        lat = sum(w * o[1] for w, o in zip(weights, top)) / total
        lon = sum(w * o[2] for w, o in zip(weights, top)) / total
        address, name, vendor, channel, security = ap_meta[dev]
        aps.append({
            "lat": round(lat, 6), "lon": round(lon, 6), "ssid": name, "address": mask(address),
            "vendor": vendor, "channel": channel, "security": security,
            "rssi": top[0][0], "heard": len(obs),
        })

    distance = sum(haversine_m(locs[i][1:3], locs[i + 1][1:3]) for i in range(len(locs) - 1))
    speeds = [r[4] for r in locs if r[4] is not None]
    summary = {
        "start": locs[0][0], "end": locs[-1][0],
        "distance_km": round(distance / 1000, 2),
        "max_speed_kmh": round(max(speeds) * 3.6) if speeds else None,
        "gps_points": len(locs),
        "devices_located": len(located),
        "aps_mapped": len(aps),
        "weak_aps": sum(1 for a in aps if a["security"] == "open" or "WEP" in (a["security"] or "")),
        "busiest_minute": max(per_minute.items(), key=lambda kv: len(kv[1]["ble"]) + len(kv[1]["wifi"]))[0][11:16]
                          if per_minute else None,
    }
    return {"track": track, "aps": aps, "summary": summary}