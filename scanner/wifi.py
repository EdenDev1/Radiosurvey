import asyncio
import re
from datetime import datetime

import db
import oui

SCAN_INTERVAL = 20   # seconds; NetworkManager won't rescan much faster anyway
FIELDS = "BSSID,SSID,CHAN,SIGNAL,SECURITY"


def parse_line(line):
    # nmcli -t separates fields with ':' and escapes ':' inside a field as '\:'
    parts = [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", line)]
    if len(parts) != 5:
        return None
    bssid, ssid, chan, signal, security = parts
    security = security.strip()
    return {
        "bssid": bssid,
        "ssid": ssid or None,                          # hidden networks have no SSID
        "chan": int(chan) if chan.isdigit() else None,
        "rssi": int(signal) // 2 - 100,                # nmcli gives 0-100%; rough dBm
        "security": security if security and security != "--" else "open",
    }


async def scan_once():
    proc = await asyncio.create_subprocess_exec(
        "nmcli", "-t", "-f", FIELDS, "dev", "wifi", "list", "--rescan", "yes",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        print(f"wifi scan failed: {err.decode().strip()}")
        return []
    aps = [parse_line(line) for line in out.decode().splitlines()]
    return [ap for ap in aps if ap]


async def run(conn):
    while True:
        ts = datetime.now().isoformat(timespec="seconds")
        aps = await scan_once()
        for ap in aps:
            addr_type, vendor = oui.classify_wifi(ap["bssid"])
            db.record(conn, "wifi", ap["bssid"], ap["ssid"], ap["rssi"], ts,
                      vendor, addr_type, ap["chan"], ap["security"])
        weak = sum(1 for ap in aps if ap["security"] == "open" or "WEP" in ap["security"])
        print(f"{ts[11:]}  wifi  {len(aps)} access points ({weak} open/WEP)")
        await asyncio.sleep(SCAN_INTERVAL)