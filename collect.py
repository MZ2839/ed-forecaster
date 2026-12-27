"""Save raw snapshots of NSW Health's live ED figures.

One snapshot:      python3 collect.py
Every 15 minutes:  python3 collect.py --loop     (Ctrl+C to stop)

Each snapshot takes two requests. Westmead's report gives the number of
triaged patients waiting at 59 of the 60 reporting hospitals; The New
Maitland Hospital, the one it leaves out, comes from its own report. Each
response is stored untouched in data/raw/, named by UTC time (New Maitland's
with -120 added), so a parsing mistake later never costs you data.
Standard library only.
"""
import argparse
import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = os.environ.get(
    "ED_URL",
    "https://rted-web-external.citc.health.nsw.gov.au/api/GetHospitalDetails/209",  # 209 = Westmead
)
# The 60th hospital, which Westmead's report never lists.
MAITLAND_URL = "https://rted-web-external.citc.health.nsw.gov.au/api/GetHospitalDetails/120"
# Tip: add your email here so NSW Health can contact you about the traffic.
USER_AGENT = "ed-forecaster-student-project/0.1"
INTERVAL = 15 * 60  # seconds; match whatever your permission allows
RETRY_WAITS = [10, 30]  # seconds before the 2nd and 3rd attempts, only when no answer arrived

BASE = Path(__file__).resolve().parent / "data"
RAW = BASE / "raw"


def fetch(url):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
        content_type = response.headers.get("Content-Type", "unknown")
    data = json.loads(body)  # raises ValueError for an empty body, a web page or broken JSON
    if not isinstance(data, dict) or not data.get("hospitalDetails"):
        raise ValueError(f"not a hospital report: {body[:80]!r}")
    return body, content_type


def collect():
    """Save one snapshot: Westmead's report, then New Maitland's with the same time.

    Returns True if Westmead's report was saved, whatever happened to New
    Maitland's: on the server, a False here stops load.py for this slot.
    """
    body = download(URL)
    if body is None:
        return False
    now = datetime.now(timezone.utc)
    path = RAW / now.strftime("%Y-%m-%d") / now.strftime("%Y%m%dT%H%M%SZ.json")
    if not save(path, body):
        return False
    # Asked only once Westmead's report worked. After a failure the server is
    # down or answering with errors, and asking it again seconds later would
    # only add to its load.
    maitland = download(MAITLAND_URL)
    if maitland is not None:
        save(path.with_name(f"{path.stem}-120.json"), maitland)
    return True


def save(path, body):
    """Write body to path whole, or not at all. Returns True if it worked."""
    temp = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(body)
        temp.replace(path)  # never leaves a half-written snapshot
    except OSError as error:  # a full disk, say; downloading again would not help
        logging.error("could not save %s: %s", path.name, error)
        return False
    logging.info("saved %s (%d bytes)", path.name, len(body))
    return True


def download(url):
    """Returns the body of one good response from url, or None."""
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            body, content_type = fetch(url)
            logging.info("downloaded %s (%s)", url, content_type)
            return body
        # The server answered, but with an error (429 "too many requests", 503...)
        # or with something that is not a hospital report. Asking again seconds
        # later would only add to its load, so wait for the next slot.
        # HTTPError comes first because it is also an OSError.
        except (urllib.error.HTTPError, ValueError) as error:
            logging.warning("%s: attempt %d failed, not retrying: %s", url, attempt + 1, error)
            break
        # No complete answer: network down, timeout, or connection cut mid-response.
        except (OSError, http.client.HTTPException) as error:
            logging.warning("%s: attempt %d failed: %s", url, attempt + 1, error)
            if attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
    logging.error("gave up on %s", url)
    return None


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
