"""Loading into PostgreSQL: no duplicates, raw files untouched, missing stays missing."""
import hashlib
from datetime import datetime, timezone

import psycopg

import load
from conftest import FIXTURE

UTC = timezone.utc


def count(dsn, table):
    with psycopg.connect(dsn) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def totals(dsn):
    return count(dsn, "snapshot"), count(dsn, "reading"), count(dsn, "hospital")


def test_loading_twice_adds_nothing_the_second_time(db, raw_dir, save, response):
    save(response)
    assert load.main(raw_dir, db) is True
    assert totals(db) == (1, 59, 59)
    assert load.main(raw_dir, db) is True
    assert totals(db) == (1, 59, 59)


def test_database_refuses_duplicates_even_if_a_file_is_loaded_again(db, raw_dir, save, response):
    """main() skips files it has loaded, but the primary keys are what really stop duplicates."""
    path = save(response)
    load.main(raw_dir, db)
    with psycopg.connect(db, autocommit=True) as conn:
        load.load_file(conn, path, "2026-12-22/20261222T095733Z.json")
    assert totals(db) == (1, 59, 59)


def snapshots(dsn):
    with psycopg.connect(dsn) as conn:
        return conn.execute("SELECT file_name, hospitals_expected, hospitals_found FROM snapshot").fetchall()


def test_new_maitland_joins_westmeads_snapshot(db, raw_dir, save, response, maitland):
    save(response)
    save(maitland, hospital=120)
    assert load.main(raw_dir, db) is True
    assert totals(db) == (1, 60, 60)
    assert snapshots(db) == [("2026-12-22/20261222T095733Z.json", 60, 60)]  # Westmead's file loads first
    assert count(db, "raw_file") == 2
    with psycopg.connect(db) as conn:
        updated = conn.execute("SELECT source_updated_at FROM reading WHERE hospital_id = 120").fetchone()[0]
    assert updated == datetime(2026, 12, 25, 1, 15, tzinfo=UTC)  # New Maitland's own lastUpdatedDate


def test_new_maitlands_file_adds_only_new_maitland(db, raw_dir, save, maitland):
    """Its other hospitals are also in Westmead's report, which is where they come from."""
    save(maitland, hospital=120)
    assert load.main(raw_dir, db) is True
    assert totals(db) == (1, 1, 1)


def test_westmeads_file_loads_after_a_fix_and_the_count_follows(db, raw_dir, save, response, maitland):
    save(b'{"hospitalDetails": [')  # Westmead's file, cut off half way
    save(maitland, hospital=120)
    assert load.main(raw_dir, db) is False
    assert totals(db) == (1, 1, 1)
    save(response)  # the same file, now complete
    assert load.main(raw_dir, db) is True
    assert totals(db) == (1, 60, 60)
    assert snapshots(db)[0][2] == 60


def test_a_file_with_an_unexpected_name_is_reported_and_the_others_still_load(db, raw_dir, save, response):
    path = save(response)
    (path.parent / "notes.json").write_text("{}")
    assert load.main(raw_dir, db) is False
    assert totals(db) == (1, 59, 59)


def test_a_database_from_before_raw_file_is_not_reloaded(db, raw_dir, save, response, monkeypatch):
    save(response)
    load.main(raw_dir, db)
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("DROP TABLE raw_file")  # as a database loaded before raw_file existed
    reread = []
    monkeypatch.setattr(load, "load_file", lambda *args: reread.append(args))
    load.main(raw_dir, db)
    assert reread == []


def test_second_run_does_not_reread_loaded_files(db, raw_dir, save, response, maitland, monkeypatch):
    """A speed-up, not a duplicate guard: after three weeks there are about 4,000 files."""
    save(response)
    save(maitland, hospital=120)
    load.main(raw_dir, db)
    reread = []
    monkeypatch.setattr(load, "load_file", lambda *args: reread.append(args))
    load.main(raw_dir, db)
    assert reread == []


def test_a_file_that_fails_half_way_leaves_nothing_behind(db, raw_dir, save, response):
    """Half a file stored would count as loaded, and the rest of it would never be retried."""
    response["reportingHospitalDetails"][30]["waitCount"] = 2**40  # too big for the database
    save(response)
    assert load.main(raw_dir, db) is False
    assert totals(db) == (0, 0, 0)


def test_raw_files_are_never_changed(db, raw_dir, save):
    path = save(FIXTURE.read_bytes())
    files_before = sorted(raw_dir.rglob("*"))
    hash_before, mtime_before = hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns
    load.main(raw_dir, db)
    assert sorted(raw_dir.rglob("*")) == files_before
    assert hashlib.sha256(path.read_bytes()).hexdigest() == hash_before
    assert path.stat().st_mtime_ns == mtime_before


def test_missing_counts_are_stored_as_null_and_zero_as_zero(db, raw_dir, save, response):
    broken, empty = response["reportingHospitalDetails"][:2]
    broken["waitCount"], empty["waitCount"] = -1, 0
    save(response)
    load.main(raw_dir, db)
    with psycopg.connect(db) as conn:
        query = "SELECT raw_wait_count, wait_count FROM reading WHERE hospital_id = %s"
        assert conn.execute(query, (broken["hospitalID"],)).fetchone() == (-1, None)
        assert conn.execute(query, (empty["hospitalID"],)).fetchone() == (0, 0)


def test_times_are_stored_in_utc_whatever_the_session_time_zone(db, raw_dir, save, response, monkeypatch):
    monkeypatch.setenv("PGTZ", "Australia/Sydney")  # libpq sets the session time zone from this
    save(response)
    load.main(raw_dir, db)
    with psycopg.connect(db) as conn:
        zone = conn.execute("SHOW TimeZone").fetchone()[0]
        fetched, updated = conn.execute(
            "SELECT fetched_at, source_updated_at FROM reading WHERE hospital_id = 209"
        ).fetchone()
    assert zone == "Australia/Sydney"  # proves the session really was in Sydney time
    assert fetched == datetime(2026, 12, 22, 9, 57, 33, tzinfo=UTC)
    assert updated == datetime(2026, 12, 22, 9, 45, 1, tzinfo=UTC)


def test_a_broken_file_is_reported_and_the_others_still_load(db, raw_dir, save, response):
    save(response, "20261222T094800Z")
    save(b'{"hospitalDetails": [', "20261222T100300Z")  # cut off half way
    assert load.main(raw_dir, db) is False
    assert totals(db) == (1, 59, 59)
    assert load.main(raw_dir, db) is False  # not marked as loaded, so it is reported every run
