"""Offline tests: absence needs affirmative evidence for both possible sessions."""
import io
import logging
import urllib.error

import pytest

from bistpanel import bulletin

from .conftest import zip_bytes

DAY = "2020-01-02"
KEY = "20200102"
ZIP = zip_bytes("synthetic.csv", b"fictional payload")


def _response(value):
    def open_url(*args, **kwargs):
        if isinstance(value, int):
            raise urllib.error.HTTPError("https://example.invalid/day", value, "synthetic", {}, None)
        if isinstance(value, Exception):
            raise value
        return io.BytesIO(value)
    return open_url


def _once(folder, fetch):
    return bulletin.download(DAY, DAY, folder, min_wait=0, max_wait=0, fetch=fetch)


@pytest.mark.parametrize("bad", [b"", b"<html>temporary service page</html>", b"PK damaged prefix", 429, 500, 503, 403,
                                  TimeoutError("synthetic timeout"), urllib.error.URLError("synthetic network outage")])
def test_uncertain_http_response_is_reported_and_next_run_can_recover(tmp_path, monkeypatch, caplog, bad):
    monkeypatch.setattr(bulletin.time, "sleep", lambda _: None)
    monkeypatch.setattr(bulletin.urllib.request, "urlopen", _response(bad))
    with caplog.at_level(logging.WARNING):
        result = _once(tmp_path, lambda url: bulletin._fetch(url, tries=2))
    assert result == {"downloaded": 0, "missing": 0, "skipped": 0, "failed": 1}
    assert KEY in caplog.text
    assert not (tmp_path / "missing.txt").exists() and not list(tmp_path.glob("*.zip"))
    monkeypatch.setattr(bulletin.urllib.request, "urlopen", _response(ZIP))
    assert _once(tmp_path, lambda url: bulletin._fetch(url, tries=1))["downloaded"] == 1
    assert (tmp_path / "thb202001021.zip").read_bytes() == ZIP


def test_unexpected_body_can_recover_inside_same_fetch(monkeypatch):
    monkeypatch.setattr(bulletin.time, "sleep", lambda _: None)
    responses = iter([b"temporary HTML", ZIP])
    monkeypatch.setattr(bulletin.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(next(responses)))
    assert bulletin._fetch("https://example.invalid/synthetic", tries=2) == ZIP


def test_only_two_definitive_http_404s_cache_absence(tmp_path, monkeypatch):
    monkeypatch.setattr(bulletin.time, "sleep", lambda _: None)
    monkeypatch.setattr(bulletin.urllib.request, "urlopen", _response(404))
    calls = []

    def fetch(url):
        calls.append(url)
        return bulletin._fetch(url, tries=1)

    assert _once(tmp_path, fetch)["missing"] == 1
    assert len(calls) == 2 and (tmp_path / "missing.txt").read_text().splitlines() == [KEY]
    assert _once(tmp_path, fetch)["skipped"] == 1 and len(calls) == 2


@pytest.mark.parametrize("result", [b"", "FAIL", "unexpected", TimeoutError("synthetic timeout")])
def test_one_absence_and_one_unknown_do_not_cache_a_day(tmp_path, caplog, result):
    responses = iter([None, result])

    def fetch(url):
        value = next(responses)
        if isinstance(value, Exception):
            raise value
        return value

    with caplog.at_level(logging.WARNING):
        assert _once(tmp_path, fetch)["failed"] == 1
    assert KEY in caplog.text
    assert not (tmp_path / "missing.txt").exists() and not list(tmp_path.glob("*.zip"))
    assert _once(tmp_path, lambda _: ZIP)["downloaded"] == 1

@pytest.mark.parametrize("body", [b"<html>intermittent</html>", b"PK incomplete"])
def test_alternate_fetch_cannot_store_a_bad_response_as_a_successful_day(tmp_path, body):
    assert _once(tmp_path, lambda _: body)["failed"] == 1
    assert not list(tmp_path.iterdir())
    assert _once(tmp_path, lambda _: ZIP)["downloaded"] == 1
