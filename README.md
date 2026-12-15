# radiosurvey

A passive Bluetooth LE and Wi-Fi survey tool for the Raspberry Pi 4. It listens for nearby devices and access points, works out who made them and whether their address is real or randomised, flags open and WEP Wi-Fi networks, and shows everything on a live web dashboard and a 3.5" touchscreen.

I built this to learn how wireless devices identify themselves, how much they give away without connecting to anything, and how to run a small project headless on a Pi from a power bank.

![Dashboard](docs/dashboard.png)

## Features

- BLE scanning with `bleak` and Wi-Fi access point scanning with `nmcli`
- Vendor lookup from the IEEE OUI list and Bluetooth SIG company IDs
- BLE address classification: public, random static, resolvable private and non-resolvable
- Wi-Fi channel, band and security tracking, with open and WEP networks flagged
- Live Flask dashboard that updates every 2 seconds, with a proximity radar, charts and a new device log
- Touchscreen view on an MHS-3.5 SPI display, opened with a RADIO button
- Everything saved to SQLite, with data older than 14 days cleaned up automatically
- Starts on boot with systemd, so it runs headless from a power bank

## How it works

1. `main.py` runs the BLE scanner, the Wi-Fi scanner and a cleanup job together using `asyncio`.
2. `scanner/ble.py` listens for BLE advertisements and records each device at most once every 10 seconds.
3. `scanner/wifi.py` asks NetworkManager for nearby access points every 20 seconds.
4. `oui.py` looks up the vendor and works out whether the address is real or randomised.
5. `db.py` saves each device and sighting to `survey.db`.
6. `web.py` serves the dashboard and a JSON API on port 5000.
7. `pidash/pidash.py` draws the touchscreen view using the same API.

It never connects to or transmits anything. It only records broadcasts that devices already send.

## Hardware

- Raspberry Pi 4 (built-in Bluetooth and Wi-Fi are enough)
- MHS-3.5" SPI touchscreen (optional)
- A power bank that can supply 5V 3A over USB-C

## Usage

Requires Python 3 on Raspberry Pi OS.

Set it up:

```
sudo apt install -y ieee-data
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
ln -s /usr/share/ieee-data/oui.csv oui.csv
mkdir -p static
curl -L -o static/chart.umd.min.js https://cdn.jsdelivr.net/npm/chart.js@4/dist/chart.umd.min.js
```

Run it manually in two terminals:

```
python main.py
python web.py
```

Then open `http://<pi-name>.local:5000` on any device on the same network.

To start it on boot instead:

```
sudo cp systemd/radiosurvey-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now radiosurvey-scan radiosurvey-web
```

## Example output

Scanner output:

```
11:34:10  ble   42:3D:6F:xx:xx:xx   -44 dBm  random-private   Apple                ?
11:34:10  ble   18:DE:50:xx:xx:xx   -56 dBm  public           Tuya Smart Inc.      TY
11:34:12  ble   E1:A1:96:xx:xx:xx   -75 dBm  random-static    -                    S19 BFB7 LE
11:34:20  wifi  3 access points (0 open/WEP)
```

Querying the database:

```
sqlite3 -header -column survey.db "SELECT kind, addr_type, vendor, COUNT(*) AS n FROM devices GROUP BY kind, addr_type, vendor ORDER BY n DESC;"
```

```
kind  addr_type         vendor           n
----  ----------------  ---------------  --
ble   random-static     Apple            6
ble   random-private    Apple            3
ble   public            Tuya Smart Inc.  1
ble   random-nonresolv  Microsoft        1
wifi  random                             1
```

## Project files

| File | Description |
|------|-------------|
| `main.py` | Starts the scanners and the cleanup job |
| `scanner/ble.py` | BLE scanner |
| `scanner/wifi.py` | Wi-Fi scanner |
| `oui.py` | Vendor lookup and address classification |
| `db.py` | Database setup, saving, upgrades and cleanup |
| `web.py` | Web dashboard and JSON API |
| `pidash/pidash.py` | Touchscreen dashboard with the RADIO view |
| `systemd/` | Service files for starting on boot |
| `static/chart.umd.min.js` | Chart.js, stored locally so the dashboard works offline |
| `survey.db` | Created when the scanner runs (not uploaded to GitHub) |
| `oui.csv` | Link to the system vendor list (not uploaded to GitHub) |

## Safety and privacy

- It is completely passive. It never connects to devices or networks and never transmits anything.
- Addresses are masked on the dashboard by default (`MASK_ADDRESSES` in `web.py`).
- `survey.db` is in `.gitignore` because it contains other people's device addresses.
- Data older than 14 days is deleted automatically.
- Device names are treated as untrusted input and escaped on the dashboard to prevent XSS.
- The dashboard has no login, so only run it on networks you trust, like your own hotspot.

Use it to learn about wireless and survey your own space, not to track people.

## What I learned

- How BLE address randomisation works, and how the top two bits of an address show its type
- How randomised Wi-Fi MAC addresses are marked with the "locally administered" bit
- How vendors can still be identified from Bluetooth company IDs, even when the address is random
- Why RSSI is only a rough guide to distance, and why Bluetooth gives no direction
- Why anything received over the air is untrusted input (XSS from device names)
- Running several scanners together with `asyncio`
- Sharing one SQLite database between processes with WAL mode
- Upgrading a database schema without losing data
- Running services on boot with systemd
- Dealing with real-world problems like blocked downloads, cached scan results and under-voltage

## Roadmap

- GPS support to map where devices were seen
- Export to CSV
- Sending alerts to Wazuh when a new open network appears
- A chart of Wi-Fi channel congestion
- Battery and uptime readout on the touchscreen

## License

MIT
