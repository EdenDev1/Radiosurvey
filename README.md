# radiosurvey

![Dashboard](docs/dashboard.png)

A passive Bluetooth LE and Wi-Fi survey tool for the Raspberry Pi 4. It logs nearby
devices to SQLite, classifies their addresses (public vs randomised), looks up
vendors, and shows everything on a live web dashboard and a 3.5" touchscreen.

## Features
- BLE scanning with `bleak`, Wi-Fi access point scanning with `nmcli`
- Vendor lookup from the IEEE OUI list and Bluetooth SIG company IDs
- BLE address classification: public, random static, resolvable private, non-resolvable
- Live Flask dashboard with a proximity radar (distance = signal strength)
- Touchscreen view on an MHS-3.5 SPI display
- Starts on boot with systemd; runs headless from a power bank
- Wi-Fi channel, band and security tracking, with open/WEP networks flagged
- Automatic cleanup of data older than 14 days

## Privacy and security
- Passive only: it listens to broadcasts devices already send and never connects or transmits
- Addresses are masked in the UI by default, and the database is git-ignored
- Device names are untrusted input (anyone can set them), so the dashboard escapes them to prevent XSS

## Setup
    sudo apt install -y ieee-data
    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    ln -s /usr/share/ieee-data/oui.csv oui.csv
    mkdir -p static && curl -L -o static/chart.umd.min.js https://cdn.jsdelivr.net/npm/chart.js@4/dist/chart.umd.min.js
    python main.py   # scanner
    python web.py    # dashboard on :5000

## What I learned

**Wireless**
- **Most phones hide their real address.** BLE devices use randomised addresses, and the
  top two bits of the first byte say which kind: `11` = random static (fixed until reboot,
  common on watches, tags and Apple's Find My beacons), `01` = resolvable private (rotates
  about every 15 minutes, used by phones and earbuds), `00` = non-resolvable.
- **Wi-Fi randomisation works differently.** A randomised Wi-Fi MAC has the "locally
  administered" bit (bit 1 of the first byte) set. iPhone hotspots do this, for example.
- **Vendors can still leak through.** Even when the address is random, many devices
  include a Bluetooth SIG company ID in their advertisements, which is how Apple and
  Microsoft devices still get identified.
- **Signal strength isn't distance.** RSSI varies with walls, bodies and antennas, so the
  radar only shows "stronger vs weaker". Bluetooth gives no direction at all, so the
  bearing on the radar is cosmetic.

**Security**
- **Data from the air is untrusted input.** Anyone can name their Bluetooth device
  `<script>…</script>`, so the dashboard escapes every name before displaying it to
  prevent XSS.
- **Privacy by design.** The tool is passive (it never connects or transmits), addresses
  are masked in the UI by default, the database is git-ignored, and old data is deleted
  after 14 days.
- **Weak Wi-Fi is easy to spot passively.** Open and WEP networks can be flagged without
  ever connecting to them.

**Engineering**
- **Running scanners side by side.** Python's `asyncio` lets the BLE scanner, Wi-Fi scanner
  and cleanup job all run together in one process.
- **Sharing a database between processes.** SQLite's WAL mode lets the scanner write while
  the dashboard reads, without "database is locked" errors.
- **Upgrading without losing data.** The database adds new columns to older versions by
  itself, so upgrades never need a fresh start.
- **Running headless.** Everything starts on boot as systemd services, so the Pi just
  needs power.
- **Real-world problems.** The IEEE vendor list blocks scripted downloads (I used Debian's
  `ieee-data` package instead), NetworkManager sometimes returns cached scan results, and
  a weak power bank causes under-voltage throttling.

    ## Licence
MIT. See [LICENSE](LICENSE).