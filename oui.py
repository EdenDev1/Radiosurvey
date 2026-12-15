import csv
from pathlib import Path

OUI_CSV = Path(__file__).resolve().parent / "oui.csv"

# Bluetooth SIG company IDs that show up in BLE manufacturer data.
# Not the full list - add more as you spot unknown IDs in your data.
BLE_COMPANIES = {
    0x0002: "Intel",
    0x0006: "Microsoft",
    0x000D: "Texas Instruments",
    0x000F: "Broadcom",
    0x004C: "Apple",
    0x0057: "Harman (JBL)",
    0x0059: "Nordic Semiconductor",
    0x0075: "Samsung",
    0x0087: "Garmin",
    0x009E: "Bose",
    0x00E0: "Google",
    0x012D: "Sony",
    0x0131: "Cypress",
    0x0157: "Huami (Amazfit)",
    0x02E5: "Espressif",
    0x038F: "Xiaomi",
    0x07D0: "Tuya",
}

_oui = None


def _load():
    global _oui
    _oui = {}
    if not OUI_CSV.exists():
        print("oui.csv missing - MAC vendor lookup disabled")
        return
    with OUI_CSV.open(newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            _oui[row["Assignment"].upper()] = row["Organization Name"].strip()


def mac_vendor(address):
    if _oui is None:
        _load()
    return _oui.get(address.replace(":", "").upper()[:6])


def _first_byte(address):
    return int(address[:2], 16)


def is_locally_administered(address):
    # Bit 1 of the first byte: set = randomised / not from the manufacturer
    return bool(_first_byte(address) & 0x02)


def _ble_random_kind(address):
    # BLE random addresses: the top two bits say which kind
    top = _first_byte(address) >> 6
    return {
        0b11: "random-static",       # fixed until reboot (bands, tags, sensors)
        0b01: "random-private",      # rotates ~15 min (phones, earbuds)
        0b00: "random-nonresolv",    # rotates, can't be linked back
    }.get(top, "random-reserved")


def classify_ble(address, address_type, company_ids):
    """Return (addr_type, vendor) for a BLE device."""
    company = next((BLE_COMPANIES[c] for c in company_ids if c in BLE_COMPANIES), None)
    if address_type == "random":
        return _ble_random_kind(address), company
    if address_type is None and is_locally_administered(address):
        return "random?", company
    return "public", mac_vendor(address) or company


def classify_wifi(address):
    """Return (addr_type, vendor) for a Wi-Fi BSSID."""
    if is_locally_administered(address):
        return "random", None
    return "public", mac_vendor(address)