"""Vehicle device signatures for radiosurvey research.

Each category is matched by BLE local-name patterns and, as a weaker hint,
by the chip/module vendor from the OUI or Bluetooth company ID. Name matches
are high confidence; vendor-only matches are "possible" and need the
behavioural backstop (moves with you, car-like dwell and signal).

These are consumer automotive accessories, the kind anyone can buy. This is
NOT a database of any organisation's equipment and is not built to identify
one. See README.md.
"""
import re

# category -> (name regexes, vendor substrings, note)
SIGNATURES = {
    "ev_infotainment": {
        "names": [r"\bBYD\b", r"\bTesla\b", r"\bMyMG\b", r"\bMG\s?i?SMART\b",
                  r"\bPolestar\b", r"\bID\.\d", r"\bi-?Pace\b"],
        "vendors": [],
        "note": "Electric-vehicle head unit / BLE key module",
    },
    "car_infotainment": {
        "names": [r"\bCarPlay\b", r"\bAndroid Auto\b", r"\bSYNC\b", r"\bUconnect\b",
                  r"\bMBUX\b", r"\bBMW\b", r"\bAudi\b", r"\bVW\b", r"\bMazda\b",
                  r"\bKia\b", r"\bHyundai\b", r"\bToyota\b", r"\bMyToyota\b"],
        "vendors": [],
        "note": "Combustion-car infotainment / connectivity module",
    },
    "dashcam": {
        "names": [r"BlackVue", r"VIOFO", r"70mai", r"Nextbase", r"DDPai",
                  r"THINKWARE", r"Street ?Guardian", r"\bDVR\b", r"Dash ?cam"],
        "vendors": [],
        "note": "Dashcam (Wi-Fi/BLE pairing)",
    },
    "obd_dongle": {
        "names": [r"OBD", r"ELM327", r"Carista", r"vgate", r"OBDeleven",
                  r"Veepeak", r"OBDLink"],
        "vendors": ["teltonika"],
        "note": "OBD-II diagnostic dongle",
    },
}

_compiled = {cat: [re.compile(p, re.I) for p in d["names"]] for cat, d in SIGNATURES.items()}


def match_name(name):
    """Return category if a name pattern matches, else None."""
    if not name:
        return None
    for cat, pats in _compiled.items():
        if any(p.search(name) for p in pats):
            return cat
    return None


def vendor_hint(vendor):
    """Return category if a vendor substring hints at a category, else None."""
    if not vendor:
        return None
    v = vendor.lower()
    for cat, d in SIGNATURES.items():
        if any(sub in v for sub in d["vendors"]):
            return cat
    return None
