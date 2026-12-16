"""Rule-based vehicle classifier + honest evaluation.

Why rules, not a trained model: a survey has only a handful of labelled
vehicle examples, so a trained classifier would memorise them, not learn.
A transparent rule set you can read and argue with is the honest tool at
this data scale. When you have hundreds of hand-labelled devices across
many drives, swap in a decision tree using features.py and keep this as the
baseline to beat.

Confidence:
  high    - explicit name signature (e.g. "BYD BLE3")
  medium  - vendor hint + car-like behaviour (moves with you, fixed address)
  low     - car-like behaviour only, brand unknown ("possible vehicle")
Everything else is "not a vehicle".
"""
import argparse
import csv
import sys
from collections import Counter

import features
import signatures

# A device "behaves like it's in a car" if it travelled with you while you
# were moving, on a stable (non-rotating) address. This REQUIRES GPS: without
# it we can't tell a passing car from a stationary shop beacon, so the
# behavioural guess is disabled and only name signatures fire. That is the
# single biggest finding of this experiment - see README.md.
def behaves_like_vehicle(f):
    if not f["is_fixed_addr"]:
        return False
    if f["minutes_seen"] < 3:
        return False
    mf = f["moving_fraction"]
    if mf is None:          # no GPS -> cannot confirm it moved with us
        return False
    return mf >= 0.5


def classify(f):
    """Return (category, confidence, reason)."""
    cat = signatures.match_name(f["name"])
    if cat:
        return cat, "high", f"name matches {cat} signature"

    vh = signatures.vendor_hint(f["vendor"])
    if vh and behaves_like_vehicle(f):
        return vh, "medium", f"vendor hints {vh} + car-like behaviour"

    if behaves_like_vehicle(f) and f["rssi_max"] is not None and f["rssi_max"] > -75:
        return "possible_vehicle", "low", "car-like behaviour, brand unknown"

    return "not_vehicle", "none", ""


def run(db_path, out_csv=None, show_all=False):
    rows = features.extract(db_path)
    results = []
    for f in rows:
        cat, conf, reason = classify(f)
        results.append({**f, "category": cat, "confidence": conf, "reason": reason})

    vehicles = [r for r in results if r["category"] != "not_vehicle"]
    vehicles.sort(key=lambda r: ({"high": 0, "medium": 1, "low": 2}[r["confidence"]],
                                 -(r["rssi_max"] or -999)))

    print(f"\n{len(rows)} BLE devices · {len(vehicles)} classified as vehicle-related\n")
    print(f"{'conf':6} {'category':17} {'min':>3} {'rssi':>5} {'move':>5}  name / vendor")
    print("-" * 78)
    for r in vehicles:
        mv = "" if r["moving_fraction"] is None else f"{r['moving_fraction']:.0%}"
        label = r["name"] or f"({r['vendor']})" or r["address"]
        print(f"{r['confidence']:6} {r['category']:17} {r['minutes_seen']:3} "
              f"{r['rssi_max'] or 0:5} {mv:>5}  {label}")

    print("\nby category:", dict(Counter(r["category"] for r in vehicles)))
    print("by confidence:", dict(Counter(r["confidence"] for r in vehicles)))

    if show_all:
        print("\n--- all devices ---")
        for r in results:
            print(f"{r['category']:17} {r['confidence']:6} {r['name'] or '-'}")

    if out_csv:
        with open(out_csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(results[0].keys()))
            w.writeheader()
            w.writerows(results)
        print(f"\nwrote {out_csv}")
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Classify vehicle devices in a survey.db")
    ap.add_argument("db", nargs="?", default="../survey.db", help="path to survey.db")
    ap.add_argument("--csv", help="write full results to this CSV")
    ap.add_argument("--all", action="store_true", help="also print every device")
    a = ap.parse_args()
    try:
        run(a.db, a.csv, a.all)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
