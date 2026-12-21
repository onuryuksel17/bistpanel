"""Offline tests: absence needs affirmative evidence for both possible sessions."""
import io
import logging
import urllib.error
import zipfile

import pytest

from bistpanel import bulletin

from .conftest import CSV_BULLETIN, xlsx_bytes, zip_bytes

DAY = "2020-01-02"
KEY = "20200102"
ZIP = zip_bytes("synthetic.csv", CSV_BULLETIN.encode())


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

def _archive(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries:
            z.writestr(name, data)
    return buf.getvalue()


def test_memberless_zip_does_not_block_next_valid_bulletin(tmp_path, caplog):
    # Regression from test/redteam-a0: even an empty ZIP has a valid central directory.
    assert _once(tmp_path, lambda _: _archive([])) == {"downloaded": 0, "missing": 0, "skipped": 0, "failed": 1}
    assert "no bulletin member" in caplog.text and not list(tmp_path.iterdir())
    assert _once(tmp_path, lambda _: ZIP)["downloaded"] == 1
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and list(rows.code) == ["AAAAA.E", "BBBBB.E", "AAAAA.F1"]
    assert list(rows.close) == [10.4, 4.9, 1.0]


@pytest.mark.parametrize(("invalid", "reason"), [
    pytest.param(zip_bytes("README.txt", CSV_BULLETIN.encode()), "no bulletin member", id="wrong-name"),
    pytest.param(zip_bytes("quotes.csv/", b""), "no bulletin member", id="directory-only"),
    pytest.param(zip_bytes("quotes.csv", b""), "empty bulletin member", id="empty-member"),
    # zip_bytes uses ZIP_STORED: change a data byte, preserving a readable directory but invalidating its CRC.
    pytest.param(ZIP.replace(b"AAAAA.E", b"AAAAZ.E", 1), "CRC", id="bad-member-crc"),
    pytest.param(zip_bytes("quotes.csv", b"an error page, not a bulletin"), "CSV", id="unreadable-csv"),
    pytest.param(zip_bytes("quotes.xls", b"not a workbook"), "workbook", id="unreadable-excel"),
])
def test_invalid_member_warns_and_retries_after_an_alternate_session_404(tmp_path, caplog, invalid, reason):
    responses = iter([None, invalid])
    result = _once(tmp_path, lambda _: next(responses))
    assert result == {"downloaded": 0, "missing": 0, "skipped": 0, "failed": 1}
    assert reason in caplog.text and KEY in caplog.text and not list(tmp_path.iterdir())
    assert _once(tmp_path, lambda _: ZIP)["downloaded"] == 1
    assert (tmp_path / "thb202001021.zip").read_bytes() == ZIP
    assert _once(tmp_path, lambda _: pytest.fail("valid cache was requested again"))["skipped"] == 1


def test_default_fetch_retries_a_memberless_zip_then_accepts_a_valid_body(monkeypatch, caplog):
    replies = iter([_archive([]), ZIP])
    monkeypatch.setattr(bulletin.time, "sleep", lambda _: None)
    monkeypatch.setattr(bulletin.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(next(replies)))
    assert bulletin._fetch("https://example.invalid/synthetic", tries=2) == ZIP
    assert "no bulletin member" in caplog.text


def test_preexisting_invalid_positive_cache_is_replaced_after_success(tmp_path, caplog):
    p = tmp_path / "thb202001021.zip"
    p.write_bytes(_archive([]))
    assert _once(tmp_path, lambda _: ZIP)["downloaded"] == 1
    assert p.read_bytes() == ZIP and "no bulletin member" in caplog.text
    assert _once(tmp_path, lambda _: pytest.fail("a healthy cache must not fetch"))["skipped"] == 1


def test_downloader_and_parser_pick_same_supported_member_after_sidecars(tmp_path):
    body = _archive([("note.txt", b"companion"), ("payload/", b""), ("payload/BULLETIN.CSV", CSV_BULLETIN.encode())])
    assert _once(tmp_path, lambda _: body)["downloaded"] == 1
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and rows.close.tolist() == [10.4, 4.9, 1.0]


def test_valid_excel_is_cached_and_parsed_unchanged(tmp_path, excel_bulletin_zip):
    body = excel_bulletin_zip.read_bytes()
    dest = tmp_path / "cache"
    assert _once(dest, lambda _: body)["downloaded"] == 1
    assert (dest / "thb202001021.zip").read_bytes() == body
    rows, bad = bulletin.parse_dir(dest)
    assert not bad and rows.code.tolist() == ["CCCCC.E"] and rows.close.tolist() == [2.55]

@pytest.mark.parametrize("kind", ["blank-workbook", "header-only-csv", "damaged-csv-rows"])
def test_readable_container_with_no_usable_bulletin_remains_retryable(tmp_path, caplog, kind):
    header = "İŞLEM KODU;KAPANIŞ FİYATI\nTRADE CODE;CLOSE\n"
    if kind == "blank-workbook":
        body = zip_bytes("sheet.xlsx", xlsx_bytes([[]]))
    else:
        text = header + ('"unfinished CSV field' if kind == "damaged-csv-rows" else "")
        body = zip_bytes("quotes.csv", text.encode())
    assert _once(tmp_path, lambda _: body)["failed"] == 1
    assert KEY in caplog.text and not list(tmp_path.iterdir())
    assert _once(tmp_path, lambda _: ZIP)["downloaded"] == 1


def test_dictionary_csv_before_real_bulletin_is_not_cached_as_the_bulletin(tmp_path):
    body = _archive([("dictionary.csv", b"field;description\ncode;instrument code\n"),
                     ("sample.CSV", CSV_BULLETIN.encode())])
    assert _once(tmp_path, lambda _: body)["downloaded"] == 1
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and rows.close.tolist() == [10.4, 4.9, 1.0]


@pytest.mark.parametrize("healthy_already_cached", [False, True])
def test_unusable_old_sibling_does_not_block_parsing_the_good_other_session(tmp_path, healthy_already_cached):
    damaged = tmp_path / "thb202001021.zip"
    original = _archive([])
    damaged.write_bytes(original)
    other = tmp_path / "thb202001022.zip"
    if healthy_already_cached:
        other.write_bytes(ZIP)
        assert _once(tmp_path, lambda _: pytest.fail("healthy second session is already cached"))["skipped"] == 1
    else:
        replies = iter([None, ZIP])
        assert _once(tmp_path, lambda _: next(replies))["downloaded"] == 1
    assert other.read_bytes() == ZIP and not (tmp_path / "missing.txt").exists()
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and rows.close.tolist() == [10.4, 4.9, 1.0]
    backups = list(tmp_path.glob("thb202001021.zip.invalid-*"))
    assert len(backups) == 1 and backups[0].read_bytes() == original

def test_totals_only_csv_is_not_a_bulletin_but_non_equity_without_a_close_is(tmp_path):
    header = "İŞLEM KODU;KAPANIŞ FİYATI\nTRADE CODE;CLOSE\n"
    summaries = "TOPLAM;0\ngenel toplam:;0\n"
    first = zip_bytes("quotes.csv", (header + summaries).encode())
    assert _once(tmp_path, lambda _: first)["failed"] == 1 and not list(tmp_path.iterdir())
    # No equity-suffix, positive-price or nonmissing-close rule is being introduced.
    good = zip_bytes("quotes.csv", (header + "SYNTH.F1;\n" + summaries).encode())
    assert _once(tmp_path, lambda _: good)["downloaded"] == 1
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and rows.iloc[0].code == "SYNTH.F1" and rows.close.isna().iloc[0]
