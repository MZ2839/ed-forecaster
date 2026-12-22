"""Failed downloads must never leave a file behind or crash the collector."""
import http.client
import re
import urllib.error

import pytest

import collect
from conftest import FIXTURE

GOOD = FIXTURE.read_bytes()


class FakeResponse:
    """Just enough of urllib's response object for collect.fetch()."""

    def __init__(self, body):
        self.body = body
        self.headers = {"Content-Type": "application/json; charset=utf-8"}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def server(monkeypatch, tmp_path):
    """Replaces the network. Each request gets the next planned result in turn."""
    monkeypatch.setattr(collect, "RAW", tmp_path)
    monkeypatch.setattr(collect.time, "sleep", lambda seconds: None)

    def plan(*results):
        requests = []

        def fake_urlopen(request, timeout):
            requests.append(request)
            result = results[len(requests) - 1]
            if isinstance(result, Exception):
                raise result
            return FakeResponse(result)

        monkeypatch.setattr(collect.urllib.request, "urlopen", fake_urlopen)
        return requests

    return plan


def saved_files(folder):
    return [p for p in folder.rglob("*") if p.is_file()]


FAILURES = {
    "network down": urllib.error.URLError("no route to host"),
    "server error": urllib.error.HTTPError(collect.URL, 503, "Service Unavailable", {}, None),
    "timeout": TimeoutError("timed out"),
    "connection cut mid-response": http.client.IncompleteRead(b'{"hosp'),
    "empty body": b"",
    "web page": b"<html><body>Down for maintenance</body></html>",
    "API error message": b'{"Message": "An error has occurred."}',
    "no hospitals": b'{"hospitalDetails": [], "waitingDetails": []}',
    "JSON but not an object": b'["not", "a", "report"]',
}


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES.keys())
def test_failed_download_saves_nothing_after_three_tries(server, tmp_path, failure):
    requests = server(failure, failure, failure)
    assert collect.collect() is False
    assert len(requests) == 3
    assert saved_files(tmp_path) == []


def test_recovers_when_a_retry_works(server, tmp_path):
    requests = server(urllib.error.URLError("blip"), GOOD)
    assert collect.collect() is True
    assert len(requests) == 2
    [saved] = saved_files(tmp_path)
    assert saved.read_bytes() == GOOD  # kept byte for byte
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}/\d{8}T\d{6}Z\.json", saved.relative_to(tmp_path).as_posix())


def test_asks_for_json(server):
    requests = server(GOOD)
    collect.collect()
    assert requests[0].get_header("Accept") == "application/json"
