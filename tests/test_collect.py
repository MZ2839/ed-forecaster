"""Failed downloads must never leave a file behind or crash the collector."""
import http.client
import re
import urllib.error

import pytest

import collect
from conftest import FIXTURE, MAITLAND_FIXTURE

GOOD = FIXTURE.read_bytes()
MAITLAND = MAITLAND_FIXTURE.read_bytes()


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


def saved(folder):
    """{path under the raw folder: contents} for every file saved."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in saved_files(folder)}


def westmead_name(files):
    [name] = [n for n in files if not n.endswith("-120.json")]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}/\d{8}T\d{6}Z\.json", name)
    return name


def test_recovers_when_a_retry_works(server, tmp_path):
    requests = server(urllib.error.URLError("blip"), GOOD, MAITLAND)
    assert collect.collect() is True
    assert len(requests) == 3
    files = saved(tmp_path)
    assert files[westmead_name(files)] == GOOD  # kept byte for byte


def test_saves_both_reports_under_one_time(server, tmp_path):
    requests = server(GOOD, MAITLAND)
    assert collect.collect() is True
    assert [r.full_url for r in requests] == [collect.URL, collect.MAITLAND_URL]
    files = saved(tmp_path)
    name = westmead_name(files)
    assert files == {name: GOOD, name.replace(".json", "-120.json"): MAITLAND}


@pytest.mark.parametrize("failure", WRONG_ANSWER.values(), ids=WRONG_ANSWER.keys())
def test_a_new_maitland_failure_keeps_westmeads_file(server, tmp_path, failure):
    requests = server(GOOD, failure, MAITLAND)  # a retry would have worked: it must not happen
    assert collect.collect() is True
    assert len(requests) == 2
    files = saved(tmp_path)
    assert files == {westmead_name(files): GOOD}


def test_new_maitland_gets_its_own_retries(server, tmp_path):
    requests = server(GOOD, urllib.error.URLError("blip"), MAITLAND)
    assert collect.collect() is True
    assert len(requests) == 3
    assert len(saved(tmp_path)) == 2


def test_new_maitland_is_not_asked_when_westmead_fails(server, tmp_path):
    requests = server(WRONG_ANSWER["too many requests"], MAITLAND)
    assert collect.collect() is False
    assert len(requests) == 1
    assert saved(tmp_path) == {}


def test_asks_for_json(server):
    requests = server(GOOD, MAITLAND)
    collect.collect()
    assert [r.get_header("Accept") for r in requests] == ["application/json"] * 2
