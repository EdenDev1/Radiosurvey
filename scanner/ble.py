import asyncio
import time
from datetime import datetime

from bleak import BleakScanner

import db
import oui

THROTTLE_SECONDS = 10


def address_type(device):
    # On Linux, bleak exposes BlueZ's properties in device.details
    details = getattr(device, "details", None)
    if isinstance(details, dict):
        return details.get("props", {}).get("AddressType")   # "public" / "random"
    return None


def make_callback(conn):
    last_printed = {}

    def on_advert(device, adv):
        now = time.monotonic()
        if now - last_printed.get(device.address, float("-inf")) < THROTTLE_SECONDS:
            return
        last_printed[device.address] = now

        ts = datetime.now().isoformat(timespec="seconds")
        name = adv.local_name
        addr_type, vendor = oui.classify_ble(
            device.address, address_type(device), adv.manufacturer_data.keys()
        )
        db.record(conn, "ble", device.address, name, adv.rssi, ts, vendor, addr_type)
        print(f"{ts[11:]}  ble   {device.address}  {adv.rssi:>4} dBm  "
              f"{addr_type:<16} {vendor or '-':<20} {name or '?'}")

    return on_advert


async def run(conn):
    scanner = BleakScanner(detection_callback=make_callback(conn))
    await scanner.start()
    try:
        while True:
            await asyncio.sleep(1)
    finally:
        await scanner.stop()