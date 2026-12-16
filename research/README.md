# Vehicle classification research

An experiment in how identifiable **vehicles** are from the Bluetooth they
broadcast, using data from the radiosurvey scanner. It classifies consumer
automotive accessories — EV/car head units, dashcams and OBD-II dongles —
the kind anyone can buy and fit.

This is a study of *device categories*, not of any person or organisation. It
does not identify who owns a device, and it is deliberately limited to
consumer car accessories.

## Method

Two signals, combined:

1. **Name signatures** (`signatures.py`) — regex patterns on the BLE local
   name (`BYD BLE3`, `BlackVue…`, `OBDeleven`, `VIOFO…`). High confidence,
   because these names are set by the manufacturer and are specific.
2. **Behavioural backstop** (`classify.py`) — does the device have a stable
   (non-rotating) address, and did it travel *with you while you were moving*?
   This needs GPS from the phone. It catches unnamed car gear and rejects
   things that just share a vendor.

Confidence levels: `high` (name match) → `medium` (vendor hint + car-like
behaviour) → `low` (car-like behaviour, brand unknown).

## Run it

    cd research
    python classify.py ../survey.db          # uses your live database
    python classify.py ../survey.db --csv out.csv --all

## Findings (first 12-min drive, ~430 BLE devices)

| Result | Count |
|--------|-------|
| EV infotainment (BYD, by name) | 2 |
| Dashcam (BlackVue, by name) | 1 |
| OBD dongle (OBDeleven, by name) | 1 |

**What the data actually establishes:**

- **Named car gear is easy and reliable to spot.** BYD EVs, BlackVue dashcams
  and OBDeleven dongles all broadcast clear, consistent names. Zero false
  positives in this category.
- **Behavioural detection is impossible without GPS.** With no location data,
  "fixed address + seen a few minutes" flagged 69 devices — nearly all phones,
  watches and my own gear. Adding the "moved with me" test (GPS) cut that to
  zero. This was the single biggest lesson: *RSSI and dwell time alone are not
  enough; you need to correlate with your own movement.*
- **Even with GPS, the low-confidence bucket is unreliable.** A stationary
  beacon you crawl past in traffic can look "car-like" for a few minutes. Only
  the name-based matches are trustworthy enough to act on.

## Limits (important)

- **Randomisation defeats behaviour-based detection.** Most phones rotate their
  address every ~15 min, so they can't be tracked across a drive, and a car
  that randomised its address would be invisible to the behavioural rule.
- **Shared hardware.** The Bluetooth/Wi-Fi modules in car gear are the same
  off-the-shelf chips used in thousands of other products, so a *vendor* alone
  proves nothing — only a specific product *name* does.
- **Small sample.** These conclusions come from a handful of labelled examples
  on one drive. They are illustrative, not statistically robust.
- **A name is not an identity.** "A BYD is nearby" says nothing about who is
  driving it or where they're going.

## Next steps

- Hand-label devices across several drives, then compare this rule baseline to
  a trained decision tree on `features.py` output (precision/recall, confusion
  matrix).
- Add a GPS-only re-run of the drive data once you've collected some.
- Test how often the same fixed-address car device reappears on different days
  — a direct measurement of how much randomisation (or its absence) affects
  trackability.
