"""The data check: gaps, a stopped collector, stale figures and missing hospitals."""
import copy
from datetime import datetime, timezone

import psycopg

import check
import load

UTC = timezone.utc


def run_check(dsn, now):
    with psycopg.connect(dsn) as conn:
        return check.find_problems(conn, now)


def test_empty_database_counts_as_stopped(db, raw_dir):
    load.main(raw_dir, db)  # creates the tables, loads nothing
    assert run_check(db, datetime(2026, 12, 22, 10, 0, tzinfo=UTC)) == (["no snapshots loaded yet"], True)


def test_all_good_on_a_real_response(db, raw_dir, save, response, maitland):
    save(response, "20261222T094800Z")
    save(maitland, "20261222T094800Z", hospital=120)
    load.main(raw_dir, db)
    assert run_check(db, datetime(2026, 12, 22, 9, 50, tzinfo=UTC)) == ([], False)


def test_reports_a_gap_in_sydney_time(db, raw_dir, save, response):
    for stamp in ["20261222T094800Z", "20261222T100300Z", "20261222T110300Z"]:
        save(response, stamp)
    load.main(raw_dir, db)
    problems, stopped = run_check(db, datetime(2026, 12, 22, 11, 10, tzinfo=UTC))
    assert stopped is False
    gaps = [p for p in problems if p.startswith("gap")]
    assert gaps == ["gap: no snapshot between Tue 22 Dec 21:03 AEDT and Tue 22 Dec 22:03 AEDT"]


def test_reports_a_stopped_collector_after_an_hour(db, raw_dir, save, response):
    save(response, "20261222T094800Z")
    load.main(raw_dir, db)
    problems, stopped = run_check(db, datetime(2026, 12, 22, 10, 49, tzinfo=UTC))
    assert stopped is True
    assert "collection has stopped: last snapshot Tue 22 Dec 20:48 AEDT" in problems


def test_one_missed_download_is_not_an_alert(db, raw_dir, save, response, maitland):
    save(response, "20261222T094800Z")
    save(maitland, "20261222T094800Z", hospital=120)
    load.main(raw_dir, db)
    assert run_check(db, datetime(2026, 12, 22, 10, 20, tzinfo=UTC)) == ([], False)


def test_a_slot_without_new_maitland_is_reported_but_not_an_alert(db, raw_dir, save, response, maitland):
    save(response, "20261222T094800Z")
    save(maitland, "20261222T094800Z", hospital=120)
    save(response, "20261222T100300Z")  # New Maitland's request failed this time
    load.main(raw_dir, db)
    problems, stopped = run_check(db, datetime(2026, 12, 22, 10, 5, tzinfo=UTC))
    assert stopped is False
    assert "missing hospitals: latest snapshot has 59 of 60" in problems
    assert "missing hospital: The New Maitland Hospital is not in the latest snapshot" in problems


def test_reports_missing_hospitals_and_stale_figures(db, raw_dir, save, response, maitland):
    save(response, "20261222T094800Z")
    save(maitland, "20261222T094800Z", hospital=120)
    later = copy.deepcopy(response)
    dropped = later["reportingHospitalDetails"].pop(0)
    stale, invalid = later["reportingHospitalDetails"][:2]
    stale["totalDurationSinceLastUpdate"] = 130
    invalid["waitCount"] = -1
    save(later, "20261222T100300Z")
    save(maitland, "20261222T100300Z", hospital=120)
    load.main(raw_dir, db)
    problems, stopped = run_check(db, datetime(2026, 12, 22, 10, 5, tzinfo=UTC))
    assert stopped is False
    assert f"missing hospital: {dropped['hospitalName']} is not in the latest snapshot" in problems
    assert "missing hospitals: latest snapshot has 59 of 60" in problems
    assert f"stale: {stale['hospitalName']} last updated 130 minutes ago" in problems
    assert f"invalid count: {invalid['hospitalName']} published -1" in problems


BROKEN = b'{"hospitalDetails": ['  # a Westmead file cut off half way: it never loads


def test_new_maitland_alone_does_not_count_as_collecting(db, raw_dir, save, response, maitland):
    """If only New Maitland's report loads for an hour, the collection has still stopped."""
    save(response, "20261222T094800Z")
    save(maitland, "20261222T094800Z", hospital=120)
    for stamp in ["20261222T100300Z", "20261222T101800Z", "20261222T103300Z", "20261222T104800Z"]:
        save(BROKEN, stamp)
        save(maitland, stamp, hospital=120)
    load.main(raw_dir, db)
    problems, stopped = run_check(db, datetime(2026, 12, 22, 10, 50, tzinfo=UTC))
    assert stopped is True
    assert "collection has stopped: last snapshot Tue 22 Dec 20:48 AEDT" in problems


def test_a_slot_whose_westmead_report_failed_is_a_gap(db, raw_dir, save, response, maitland):
    for stamp in ["20261222T094800Z", "20261222T101800Z"]:
        save(response, stamp)
        save(maitland, stamp, hospital=120)
    save(BROKEN, "20261222T100300Z")
    save(maitland, "20261222T100300Z", hospital=120)
    load.main(raw_dir, db)
    problems, stopped = run_check(db, datetime(2026, 12, 22, 10, 20, tzinfo=UTC))
    assert "gap: no snapshot between Tue 22 Dec 20:48 AEDT and Tue 22 Dec 21:18 AEDT" in problems
