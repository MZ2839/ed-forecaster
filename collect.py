"""Save raw snapshots of NSW Health's live ED figures.

One snapshot:      python3 collect.py
Every 15 minutes:  python3 collect.py --loop     (Ctrl+C to stop)

One request returns the number of triaged patients waiting at 59 of the 60
reporting hospitals (all but The New Maitland Hospital, which the source
leaves out of this list). Each response is stored untouched in data/raw/,
named by UTC time, so a parsing mistake later never costs you data.
Standard library only.
"""
import argparse
import http.client
import json
import logging
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = os.environ.get(
    "ED_URL",
    "https://rted-web-external.citc.health.nsw.gov.au/api/GetHospitalDetails/209",  # 209 = Westmead
)
# Tip: add your email here so NSW Health can contact you about the traffic.
USER_AGENT = "ed-forecaster-student-project/0.1"
INTERVAL = 15 * 60  # seconds; match whatever your permission allows
RETRY_WAITS = [10, 30]  # seconds before the 2nd and 3rd attempts

BASE = Path(__file__).resolve().parent / "data"
RAW = BASE / "raw"


def fetch():
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    request = urllib.request.Request(URL, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
        content_type = response.headers.get("Content-Type", "unknown")
    data = json.loads(body)  # raises ValueError for an empty body, a web page or broken JSON
    if not isinstance(data, dict) or not data.get("hospitalDetails"):
        raise ValueError(f"not a hospital report: {body[:80]!r}")
    return body, content_type


def collect():
    """Save one snapshot. Returns True if it worked."""
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            body, content_type = fetch()
            now = datetime.now(timezone.utc)
            folder = RAW / now.strftime("%Y-%m-%d")
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / now.strftime("%Y%m%dT%H%M%SZ.json")
            temp = path.with_suffix(".tmp")
            temp.write_bytes(body)
            temp.replace(path)  # never leaves a half-written snapshot
            logging.info("saved %s (%d bytes, %s)", path.name, len(body), content_type)
            return True
        # OSError: network, timeout, HTTP error or disk. HTTPException: connection
        # cut mid-response. ValueError: the body is not a hospital report.
        except (OSError, http.client.HTTPException, ValueError) as error:
            logging.warning("attempt %d failed: %s", attempt + 1, error)
            if attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
    logging.error("gave up on this snapshot")
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--loop", action="store_true", help="run every 15 minutes")
    args = parser.parse_args()

    BASE.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(BASE / "collect.log")],
    )

    if not args.loop:
        raise SystemExit(0 if collect() else 1)
    try:
        while True:
            # Wait first, so a restart never sends two requests seconds apart.
            time.sleep(INTERVAL - time.time() % INTERVAL)  # next :00/:15/:30/:45
            collect()
    except KeyboardInterrupt:
        logging.info("stopped")


if __name__ == "__main__":
    main()
