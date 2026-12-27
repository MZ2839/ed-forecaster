"""Load the raw snapshots in data/raw/ into PostgreSQL.

    python load.py

Safe to run as often as you like: files already loaded are skipped, and the
database refuses duplicate rows anyway. Raw files are only ever read.
Set DATABASE_URL to use a database other than the local "ed_forecaster".
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
RAW = HERE / "data" / "raw"
SCHEMA = HERE / "schema.sql"
DATABASE_URL = os.environ.get("DATABASE_URL", "dbname=ed_forecaster")
STALE_MINUTES = 120  # the public site shows "NA" for figures older than this
EXTRA_SUFFIX = "-120"  # added by collect.py to New Maitland's file name


def is_missing(wait_count, threshold, minutes_since_update):
    """True when a published count should not be used.

    This is the rule the public NSW Health site uses to show "NA" instead of
    a number, except one part: the site also hides counts for a district
    during outages it announces on a separate page, which this code does
    not read.
    """
    if wait_count is None or minutes_since_update is None:
        return True
    if wait_count < 0:
        return True
    if threshold is not None and wait_count > threshold:
        return True
    return minutes_since_update > STALE_MINUTES


def parse_source_time(text):
    """Read a source timestamp as UTC.

    The API sends UTC without saying so ("2026-12-22T09:45:01"): the public
    page showed that same moment as 8:45 pm Sydney time.
    """
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def fetched_at_from_name(path):
    """collect.py names each file by its UTC download time, e.g. 20261222T095733Z.json.

    New Maitland's report from the same download time adds the hospital's ID:
    20261222T095733Z-120.json.
    """
    return datetime.strptime(path.stem.split("-")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def is_extra_report(path):
    """True for New Maitland's report, saved with the same time as Westmead's."""
    return path.stem.endswith(EXTRA_SUFFIX)


def load_order(path):
    """By time, and within one time Westmead's report before New Maitland's.

    Compared as text, so a badly named file cannot stop the sort; it fails in
    load_file instead, where it is reported and the other files still load.
    """
    return path.parent.name, path.stem.split("-")[0], is_extra_report(path)


def parse_snapshot(data, fetched_at):
    """Turn one API response into one row per hospital.

    Returns (hospitals the source says report, rows).
    """
    main = data["hospitalDetails"][0]
    waiting = data["waitingDetails"][0] if data.get("waitingDetails") else {}
    hospitals = [{**main, **waiting}] + data.get("reportingHospitalDetails", [])

    # Only the requested hospital comes with an exact update time; the others
    # say "updated N minutes ago". So date them all from that exact time.
    if waiting.get("lastUpdatedDate") and waiting.get("totalDurationSinceLastUpdate") is not None:
        anchor = parse_source_time(waiting["lastUpdatedDate"])
        anchor_minutes = waiting["totalDurationSinceLastUpdate"]
    else:
        anchor, anchor_minutes = fetched_at, 0

    rows = []
    for hospital in hospitals:
        count = hospital.get("waitCount")
        minutes = hospital.get("totalDurationSinceLastUpdate")
        rows.append({
            "hospital_id": hospital["hospitalID"],
            "name": hospital["hospitalName"].strip(),
            "district": hospital.get("districtName"),
            "raw_wait_count": count,
            "wait_count": None if is_missing(count, hospital.get("waitCountThreshold"), minutes) else count,
            "minutes_since_update": minutes,
            "source_updated_at": None if minutes is None else anchor - timedelta(minutes=minutes - anchor_minutes),
        })
    expected = (data.get("reportingHospitals") or [{}])[0].get("totalHospitalsCount")
    return expected, rows


def load_file(conn, path, file_name):
    """Load one raw file. All of it goes in, or none of it does."""
    fetched_at = fetched_at_from_name(path)
    expected, rows = parse_snapshot(json.loads(path.read_bytes()), fetched_at)
    if is_extra_report(path):
        # New Maitland's report also lists a few nearby hospitals, which
        # Westmead's report already gives for this time. Keep only its own.
        rows = rows[:1]
    with conn.transaction():
        conn.execute(
            "INSERT INTO snapshot (fetched_at, file_name, hospitals_expected, hospitals_found)"
            " VALUES (%s, %s, %s, 0) ON CONFLICT DO NOTHING",
            (fetched_at, file_name, expected),
        )
        for row in rows:
            conn.execute(
                "INSERT INTO hospital (hospital_id, name, district)"
                " VALUES (%(hospital_id)s, %(name)s, %(district)s) ON CONFLICT DO NOTHING",
                row,
            )
            conn.execute(
                "INSERT INTO reading (fetched_at, hospital_id, raw_wait_count, wait_count,"
                " minutes_since_update, source_updated_at)"
                " VALUES (%(fetched_at)s, %(hospital_id)s, %(raw_wait_count)s, %(wait_count)s,"
                " %(minutes_since_update)s, %(source_updated_at)s) ON CONFLICT DO NOTHING",
                {**row, "fetched_at": fetched_at},
            )
        conn.execute(
            "INSERT INTO raw_file (file_name, fetched_at) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (file_name, fetched_at),
        )
        conn.execute(
            "UPDATE snapshot SET hospitals_found = (SELECT count(*) FROM reading WHERE fetched_at = %s)"
            " WHERE fetched_at = %s",
            (fetched_at, fetched_at),
        )


def main(raw_dir=RAW, dsn=DATABASE_URL):
    """Load every raw file not loaded yet. Returns False if any file could not be loaded."""
    failed = loaded = 0
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(SCHEMA.read_text())
        done = {name for (name,) in conn.execute("SELECT file_name FROM raw_file")}
        for path in sorted(raw_dir.glob("*/*.json"), key=load_order):
            name = path.relative_to(raw_dir).as_posix()
            if name in done:
                continue
            try:
                load_file(conn, path, name)
                loaded += 1
            # A broken file is logged and skipped so the rest still load. It is not
            # marked as loaded, so it is reported again on every run until fixed.
            except (AttributeError, KeyError, IndexError, TypeError, ValueError, psycopg.DataError) as error:
                failed += 1
                logging.error("could not load %s: %r", name, error)
    logging.info("loaded %d new file(s), %d failed, %d already loaded", loaded, failed, len(done))
    return failed == 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(0 if main() else 1)
