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

    ## Licence
MIT. See [LICENSE](LICENSE).