"""Report problems in the collected data.

    python check.py

Prints gaps between snapshots, stale or invalid figures and missing
hospitals, or "all good". Reads the database only, so run load.py first.

Exit status 1 means Westmead's report has not loaded for an hour (or the
check could not run at all, for example because the database is down).
New Maitland's report alone does not count: it holds one hospital of 60. That is
what a server alert should watch. A single missed download, or a hospital
whose own feed goes quiet, is printed but does not set it.
Times are shown in Sydney time; the database keeps UTC.
"""
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg

from load import DATABASE_URL, EXTRA_SUFFIX, STALE_MINUTES

SYDNEY = ZoneInfo("Australia/Sydney")
MAX_GAP_MINUTES = 20  # snapshots are 15 minutes apart, plus time for retries
STOPPED_MINUTES = 60  # four missed downloads in a row
# The download times whose Westmead report loaded. Only those count as a
# working collection: a time can also hold New Maitland's report alone, when
# Westmead's file failed to load.
COLLECTED = "SELECT fetched_at FROM raw_file WHERE file_name NOT LIKE %s"
EXTRA_REPORT = f"%{EXTRA_SUFFIX}.json"  # New Maitland's files, by the rule load.py uses


def show(moment):
    return moment.astimezone(SYDNEY).strftime("%a %d %b %H:%M %Z")


def find_problems(conn, now):
    """Returns (problems, stopped): a list of messages, and whether collection has stopped."""
    latest = conn.execute("SELECT max(fetched_at) FROM snapshot").fetchone()[0]
    if latest is None:
        return ["no snapshots loaded yet"], True

    problems = []
    collected = conn.execute(f"SELECT max(fetched_at) FROM ({COLLECTED}) AS c", (EXTRA_REPORT,)).fetchone()[0]
    stopped = collected is None or now - collected > timedelta(minutes=STOPPED_MINUTES)
    if stopped:
        last = show(collected) if collected else "never"
        problems.append(f"collection has stopped: last snapshot {last}")

    gaps = conn.execute(
        "SELECT previous, fetched_at FROM ("
        f"  SELECT fetched_at, lag(fetched_at) OVER (ORDER BY fetched_at) AS previous FROM ({COLLECTED}) AS c"
        ") AS s WHERE fetched_at - previous > %s ORDER BY fetched_at",
        (EXTRA_REPORT, timedelta(minutes=MAX_GAP_MINUTES)),
    )
    for previous, after in gaps:
        problems.append(f"gap: no snapshot between {show(previous)} and {show(after)}")

    unusable = conn.execute(
        "SELECT h.name, r.raw_wait_count, r.minutes_since_update"
        " FROM reading r JOIN hospital h USING (hospital_id)"
        " WHERE r.fetched_at = %s AND r.wait_count IS NULL ORDER BY h.name",
        (latest,),
    )
    for name, raw, minutes in unusable:
        if minutes is None or minutes > STALE_MINUTES:
            problems.append(f"stale: {name} last updated {minutes} minutes ago")
        else:
            problems.append(f"invalid count: {name} published {raw}")

    expected, found = conn.execute(
        "SELECT hospitals_expected, hospitals_found FROM snapshot WHERE fetched_at = %s", (latest,)
    ).fetchone()
    if expected is not None and found < expected:
        problems.append(f"missing hospitals: latest snapshot has {found} of {expected}")

    absent = conn.execute(
        "SELECT name FROM hospital WHERE hospital_id NOT IN"
        " (SELECT hospital_id FROM reading WHERE fetched_at = %s) ORDER BY name",
        (latest,),
    )
    for (name,) in absent:
        problems.append(f"missing hospital: {name} is not in the latest snapshot")

    return problems, stopped


if __name__ == "__main__":
    with psycopg.connect(DATABASE_URL) as conn:
        problems, stopped = find_problems(conn, datetime.now(timezone.utc))
    print("\n".join(problems) or "all good")
    sys.exit(1 if stopped else 0)
