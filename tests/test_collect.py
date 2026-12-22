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


# No complete answer arrived, so trying again soon is reasonable.
NO_ANSWER = {
    "network down": urllib.error.URLError("no route to host"),
    "timeout": TimeoutError("timed out"),
    "connection cut mid-response": http.client.IncompleteRead(b'{"hosp'),
}
# The server answered. Asking again seconds later would only add to its load.
WRONG_ANSWER = {
    "too many requests": urllib.error.HTTPError(collect.URL, 429, "Too Many Requests", {}, None),
    "server error": urllib.error.HTTPError(collect.URL, 503, "Service Unavailable", {}, None),
    "empty body": b"",
    "web page": b"<html><body>Down for maintenance</body></html>",
    "API error message": b'{"Message": "An error has occurred."}',
    "no hospitals": b'{"hospitalDetails": [], "waitingDetails": []}',
    "JSON but not an object": b'["not", "a", "report"]',
}


@pytest.mark.parametrize("failure", NO_ANSWER.values(), ids=NO_ANSWER.keys())
def test_no_answer_is_tried_three_times_and_saves_nothing(server, tmp_path, failure):
    requests = server(failure, failure, failure)
    assert collect.collect() is False
    assert len(requests) == 3
    assert saved_files(tmp_path) == []


@pytest.mark.parametrize("failure", WRONG_ANSWER.values(), ids=WRONG_ANSWER.keys())
def test_a_wrong_answer_is_not_asked_again_and_saves_nothing(server, tmp_path, failure):
    requests = server(failure, GOOD, GOOD)  # a retry would have worked: it must not happen
    assert collect.collect() is False
    assert len(requests) == 1
    assert saved_files(tmp_path) == []


def test_a_disk_error_does_not_download_again(server, tmp_path, monkeypatch):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the raw folder should be")
    monkeypatch.setattr(collect, "RAW", blocked)
    requests = server(GOOD, GOOD, GOOD)
    assert collect.collect() is False
    assert len(requests) == 1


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
