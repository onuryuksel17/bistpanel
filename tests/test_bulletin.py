import pandas as pd
import pytest

from bistpanel import bulletin

from .conftest import CSV_BULLETIN, zip_bytes


def test_parse_csv_bulletin(csv_bulletin_zip):
    d = bulletin.parse_zip(csv_bulletin_zip)
    assert list(d.code) == ["AAAAA.E", "BBBBB.E", "AAAAA.F1"]
    a = d.set_index("code").loc["AAAAA.E"]
    assert a.date == pd.Timestamp("2020-01-02")
    assert a.close == pytest.approx(10.40)
    assert a.prev == pytest.approx(10.00)
    assert a.vwap == pytest.approx(10.25)
    assert a.volume == pytest.approx(97560)
    assert d.set_index("code").loc["BBBBB.E", "ca"] == "BEDELSIZ"


def test_parse_excel_bulletin(excel_bulletin_zip):
    d = bulletin.parse_zip(excel_bulletin_zip)
    assert list(d.code) == ["CCCCC.E"]  # the "toplam" line is not an instrument code
    r = d.iloc[0]
    assert r.date == pd.Timestamp("2010-03-15")
    assert r.close == pytest.approx(2.55)
    assert r.volume == pytest.approx(19841)
    assert r.sheet == "ULUSAL"


def test_parse_dir_equities_only(tmp_path, csv_bulletin_zip, excel_bulletin_zip):
    d, bad = bulletin.parse_dir(tmp_path, equities_only=True)
    assert not bad
    assert set(d.code) == {"AAAAA.E", "BBBBB.E", "CCCCC.E"}
    assert d.date.min() == pd.Timestamp("2010-03-15")


def test_download_resumes_and_records_holidays(tmp_path):
    calls = []

    def fake_fetch(url):
        calls.append(url)
        if "20200101" in url:  # holiday: 404 for both sessions
            return None
        return zip_bytes("synthetic.csv", CSV_BULLETIN.encode())

    out = bulletin.download("2020-01-01", "2020-01-02", tmp_path, min_wait=0, max_wait=0, fetch=fake_fetch)
    assert out == {"downloaded": 1, "missing": 1, "skipped": 0, "failed": 0}
    assert (tmp_path / "thb202001021.zip").exists()
    assert (tmp_path / "missing.txt").read_text().split() == ["20200101"]
    # second run: nothing is requested again
    n = len(calls)
    out = bulletin.download("2020-01-01", "2020-01-02", tmp_path, min_wait=0, max_wait=0, fetch=fake_fetch)
    assert out["skipped"] == 2 and len(calls) == n


def test_download_session_order():
    urls = []
    bulletin_old = pd.Timestamp("2012-05-02")

    def fake_fetch(url):
        urls.append(url)
        return None

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        bulletin.download(bulletin_old, bulletin_old, tmp, min_wait=0, max_wait=0, fetch=fake_fetch)
    # up to 2016 the end-of-day file (session 2) is tried first
    assert urls[0].endswith("thb201205022.zip") and urls[1].endswith("thb201205021.zip")
