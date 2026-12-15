import asyncio

import db
from scanner import ble, wifi

RETENTION_DAYS = 14        # keep this many days of history
PRUNE_EVERY_HOURS = 6      # how often to clean up


async def maintenance(conn):
    while True:
        sightings, devices = db.prune(conn, RETENTION_DAYS)
        if sightings or devices:
            print(f"cleanup: removed {sightings} sightings and {devices} devices "
                  f"older than {RETENTION_DAYS} days")
        await asyncio.sleep(PRUNE_EVERY_HOURS * 3600)


async def main():
    conn = db.connect()
    print("radiosurvey running... Ctrl+C to stop")
    try:
        await asyncio.gather(ble.run(conn), wifi.run(conn), maintenance(conn))
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")