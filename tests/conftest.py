import json
from pathlib import Path

import psycopg
import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "GetHospitalDetails-209.json"
MAITLAND_FIXTURE = Path(__file__).parent / "fixtures" / "GetHospitalDetails-120.json"
TEST_DB = "dbname=ed_forecaster_test"


@pytest.fixture
def response():
    """A real API response for Westmead (ID 209), captured 22 Dec 2026 at 09:57 UTC."""
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def maitland():
    """A real API response for The New Maitland Hospital (ID 120), captured 25 Dec 2026 at 01:26 UTC."""
    return json.loads(MAITLAND_FIXTURE.read_text())


@pytest.fixture
def db():
    """An empty test database. Refuses to wipe any database not named *_test."""
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        name = conn.info.dbname
        assert name.endswith("_test"), f"refusing to wipe {name}"
        conn.execute("DROP TABLE IF EXISTS raw_file, reading, snapshot, hospital")
    return TEST_DB


@pytest.fixture
def raw_dir(tmp_path):
    """A throwaway stand-in for data/raw/."""
    return tmp_path / "raw"


@pytest.fixture
def save(raw_dir):
    """Returns a function that writes a response into raw_dir the way collect.py names files."""

    def save_snapshot(data, stamp="20261222T095733Z", hospital=None):
        """hospital=120 names the file the way collect.py names New Maitland's report."""
        folder = raw_dir / f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (f"{stamp}.json" if hospital is None else f"{stamp}-{hospital}.json")
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        return path

    return save_snapshot
