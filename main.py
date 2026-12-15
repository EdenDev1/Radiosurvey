import asyncio

import db
from scanner import ble, wifi


async def main():
    conn = db.connect()
    print("radiosurvey running... Ctrl+C to stop")
    try:
        await asyncio.gather(ble.run(conn), wifi.run(conn))
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")