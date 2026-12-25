"""Turning one API response into rows. No database needed."""
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import load

UTC = timezone.utc
FETCHED = datetime(2026, 12, 22, 9, 57, 33, tzinfo=UTC)
UPDATED = datetime(2026, 12, 22, 9, 45, 1, tzinfo=UTC)  # Westmead's lastUpdatedDate


def rows_by_id(response):
    expected, rows = load.parse_snapshot(response, FETCHED)
    return {row["hospital_id"]: row for row in rows}


def first_other(response):
    return response["reportingHospitalDetails"][0]


@pytest.fixture
def sydney_clock(monkeypatch):
    """Runs a test as if the computer's clock were set to Sydney time.

    A UTC server would hide a bug that treats a time without a zone as local time.
    """
    monkeypatch.setenv("TZ", "Australia/Sydney")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


# Parsing


def test_reads_every_hospital_in_a_real_response(response):
    expected, rows = load.parse_snapshot(response, FETCHED)
    assert expected == 60
    assert len(rows) == 59
    assert len({row["hospital_id"] for row in rows}) == 59


def test_requested_hospital_gets_its_exact_update_time(response):
    westmead = rows_by_id(response)[209]
    assert westmead["name"] == "Westmead Hospital"
    assert westmead["district"] == "Western Sydney Local Health District"
    assert westmead["raw_wait_count"] == westmead["wait_count"] == 10
    assert westmead["minutes_since_update"] == 12
    assert westmead["source_updated_at"] == UPDATED


def test_other_hospitals_are_timed_from_that_exact_time(response):
    blacktown = rows_by_id(response)[19]
    assert blacktown["wait_count"] == 6
    assert blacktown["source_updated_at"] == UPDATED


def test_an_older_figure_is_dated_earlier(response):
    first_other(response)["totalDurationSinceLastUpdate"] = 42  # 30 minutes older than Westmead's
    row = rows_by_id(response)[first_other(response)["hospitalID"]]
    assert row["source_updated_at"] == UPDATED - timedelta(minutes=30)


def test_without_an_exact_time_the_fetch_time_is_used(response):
    response["waitingDetails"] = []
    rows = rows_by_id(response)
    assert rows[209]["wait_count"] is None  # nothing published for Westmead itself
    assert rows[19]["source_updated_at"] == FETCHED - timedelta(minutes=12)


@pytest.mark.parametrize("text", ["2026-12-22T09:45:01", "2026-12-22T09:45:01Z", "2026-12-22T20:45:01+11:00"])
def test_source_times_are_read_as_utc(sydney_clock, text):
    parsed = load.parse_source_time(text)
    assert parsed == UPDATED
    assert parsed.utcoffset() == timedelta(0)


def test_fetch_time_comes_from_the_file_name():
    assert load.fetched_at_from_name(Path("20261222T095733Z.json")) == FETCHED


def test_fetch_time_ignores_the_hospital_suffix():
    assert load.fetched_at_from_name(Path("20261222T095733Z-120.json")) == FETCHED


# Missing values: the same rule the public site uses to show "NA"

UNUSABLE = {
    "negative count": ("waitCount", -1),
    "above the threshold of 100": ("waitCount", 101),
    "no count": ("waitCount", None),
    "over 2 hours old": ("totalDurationSinceLastUpdate", 121),
    "unknown age": ("totalDurationSinceLastUpdate", None),
}


@pytest.mark.parametrize("field, value", UNUSABLE.values(), ids=UNUSABLE.keys())
def test_unusable_counts_are_missing_not_zero(response, field, value):
    first_other(response)[field] = value
    row = rows_by_id(response)[first_other(response)["hospitalID"]]
    assert row["wait_count"] is None
    assert row["raw_wait_count"] == first_other(response)["waitCount"]  # what was published is kept


REAL = {"zero patients": (0, 12), "exactly the threshold": (100, 12), "exactly 2 hours old": (5, 120)}


@pytest.mark.parametrize("count, minutes", REAL.values(), ids=REAL.keys())
def test_edge_values_are_real_counts(response, count, minutes):
    first_other(response)["waitCount"] = count
    first_other(response)["totalDurationSinceLastUpdate"] = minutes
    assert rows_by_id(response)[first_other(response)["hospitalID"]]["wait_count"] == count
