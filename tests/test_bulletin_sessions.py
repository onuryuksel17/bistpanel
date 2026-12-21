"""Synthetic trading days. No network or exchange data."""
import io
import os
from datetime import date, timedelta

import pandas as pd
import pytest
from openpyxl import Workbook

from bistpanel import actions, bulletin

from .conftest import CSV_BULLETIN, xlsx_bytes, zip_bytes

KEY = "20110412"
HEADER = [
    "İŞLEM KODU", "ÖNCEKİ KAPANIŞ", "AÇILIŞ FİYATI", "EN DÜŞÜK", "EN YÜKSEK", "KAPANIŞ FİYATI",
    "TOPLAM İŞLEM HACMİ", "TOPLAM İŞLEM MİKTARI", "AĞIRLIKLI ORTALAMA FİYAT", "GÜNLÜK\nAĞIRLIKLI ORTALAMA FİYAT",
]
AM = ["SYNTH.E", 9, 10, 8, 12, 11, 300, 30, 10]
PM = ["SYNTH.E", 11, 11, 10, 15, 13, 260, 20, 13, 11.2]
MERGED = ["prev", "open", "low", "high", "value", "volume"]
CSV = zip_bytes("quotes.csv", CSV_BULLETIN.encode())


def book(*rows):
    return zip_bytes("quotes.xlsx", xlsx_bytes([HEADER[:len(rows[0])], *rows]))


def save(folder, session, body, day=KEY):
    path = folder / f"thb{day}{session}.zip"
    path.write_bytes(body)
    return path


def get(folder, fetch, day=KEY):
    return bulletin.download(day, day, folder, min_wait=0, max_wait=0, fetch=fetch)


def no_fetch(url):
    pytest.fail(f"unexpected request for {url}")


def daily(folder, **options):
    rows, errors = bulletin.parse_dir(folder, **options)
    assert not errors
    assert not rows.duplicated(["date", "code"]).any()
    return rows.set_index("code")


@pytest.mark.parametrize("cached", [False, True])
def test_download_both_sessions_and_resume_from_pm_only(tmp_path, cached):
    calls = []
    if cached:
        save(tmp_path, 2, book(PM))

    def fetch(url):
        calls.append(url[-5])
        return book(AM if url.endswith("1.zip") else PM)

    assert get(tmp_path, fetch)["downloaded"] == 1
    assert calls == (["1"] if cached else ["2", "1"])
    row = daily(tmp_path, limit=1).loc["SYNTH.E"]
    assert row[MERGED].tolist() == [9, 10, 8, 15, 560, 50]
    assert row.close == 13 and row.vwap == pytest.approx(11.2)
    assert pd.isna(row.session_issue)
    assert get(tmp_path, no_fetch)["skipped"] == 1


def test_match_by_code_and_fail_closed_per_instrument(tmp_path):
    save(tmp_path, 1, book(AM, ["MIX.E", *AM[1:]], ["ONE.E", *AM[1:]]))
    save(tmp_path, 2, book(["MIX.E", 12, *PM[2:]], PM, ["TWO.E", *PM[1:]]))
    rows = daily(tmp_path)
    assert rows.loc["SYNTH.E", MERGED].tolist() == [9, 10, 8, 15, 560, 50]
    for code, issue in [("MIX.E", "session_mismatch"), ("TWO.E", "missing_first_session")]:
        row = rows.loc[code]
        assert row[MERGED].isna().all() and row.session_issue == issue
        assert row.close == 13 and row.vwap == pytest.approx(11.2)
    assert rows.loc["ONE.E", [*MERGED, "close", "vwap"]].isna().all()
    assert rows.loc["ONE.E", "session_issue"] == "missing_second_session"


@pytest.mark.parametrize("first", [None, b"not a ZIP", "FAIL"])
def test_missing_first_session_keeps_only_daily_fields(tmp_path, first):
    assert get(tmp_path, lambda url: book(PM) if url.endswith("2.zip") else first)["downloaded"] == 1
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[MERGED].isna().all()
    assert row.session_issue == "missing_first_session"
    assert row.close == 13 and row.vwap == pytest.approx(11.2)
    assert get(tmp_path, lambda url: book(AM) if url.endswith("1.zip") else no_fetch(url))["downloaded"] == 1
    assert daily(tmp_path).loc["SYNTH.E", "volume"] == 50


def test_old_single_zip_is_not_silently_promoted_to_a_day(tmp_path, excel_bulletin_zip):
    # The per-file interface still exposes the session fields, explicitly labelled.
    raw = bulletin.parse_zip(excel_bulletin_zip).iloc[0]
    assert raw.volume == 19841 and raw.session == 2
    row = daily(tmp_path).loc["CCCCC.E"]
    assert row.close == 2.55 and row[[*MERGED, "vwap"]].isna().all()
    assert row.session_issue == "missing_first_session"


def test_missing_daily_vwap_and_incomplete_extremes_do_not_use_session_values(tmp_path):
    save(tmp_path, 1, book([*AM[:3], None, *AM[4:]]))
    save(tmp_path, 2, book(PM[:-1]))
    row = daily(tmp_path).loc["SYNTH.E"]
    assert pd.isna(row.vwap) and pd.isna(row.low)
    assert row.high == 15 and row.volume == 50


@pytest.mark.parametrize("second", [None, zip_bytes("notice.xlsx", xlsx_bytes([["İkinci seans yapılmamıştır."]]))])
def test_confirmed_single_session_survives_restart(tmp_path, second):
    assert get(tmp_path, lambda url: second if url.endswith("2.zip") else book(AM))["downloaded"] == 1
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[MERGED].tolist() == [9, 10, 8, 12, 300, 30]
    assert row.close == 11 and row.vwap == 10
    assert get(tmp_path, no_fetch)["skipped"] == 1


def test_notice_instead_of_second_session_via_default_fetch(tmp_path, monkeypatch):
    calls = []
    notice = zip_bytes("note.xls", xlsx_bytes([["2. seans yapılmamıştır"]]))

    def open_url(req, **kwargs):
        calls.append(req.full_url[-5])
        return io.BytesIO(notice if calls[-1] == "2" else book(AM))

    monkeypatch.setattr(bulletin.urllib.request, "urlopen", open_url)
    monkeypatch.setattr(bulletin.time, "sleep", lambda _: None)
    result = bulletin.download("20120302", "20120302", tmp_path)
    assert result["downloaded"] == 1 and calls == ["2", "1"]
    assert daily(tmp_path).loc["SYNTH.E", "close"] == 11


def test_uncertain_second_session_is_not_a_half_day(tmp_path):
    save(tmp_path, 1, book(AM))
    assert get(tmp_path, lambda _: "FAIL")["failed"] == 1
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[[*MERGED, "close", "vwap"]].isna().all()
    assert row.session_issue == "missing_second_session"
    assert get(tmp_path, lambda _: book(PM))["downloaded"] == 1
    assert daily(tmp_path).loc["SYNTH.E", "close"] == 13


def copies(conflict=False):
    wb = Workbook()
    ws = wb.active
    ws.title = "N2- 1 (2)"
    ws.append([*HEADER[:8], HEADER[-1]])
    ws.append([*PM[:8], PM[-1]])
    ws = wb.create_sheet("N2- 1")
    ws.append(HEADER[:-1])
    ws.append([*PM[:5], 14 if conflict else 13, *PM[6:-1]])
    out = io.BytesIO()
    wb.save(out)
    return zip_bytes("copies.xlsx", out.getvalue())


def test_complementary_sheets_keep_both_vwaps_and_count_once(tmp_path):
    save(tmp_path, 1, book(AM))
    path = save(tmp_path, 2, copies())
    rows = bulletin.parse_zip(path)
    assert len(rows) == 1 and rows.iloc[0].vwap == 13
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row.vwap == pytest.approx(11.2) and row.volume == 50


def test_conflicting_sheet_copies_raise_and_are_not_cached(tmp_path):
    body = copies(conflict=True)
    path = save(tmp_path, 2, body)
    with pytest.raises(ValueError, match="conflicting"):
        bulletin.parse_zip(path)
    rows, bad = bulletin.parse_dir(tmp_path)
    assert rows.empty and len(bad) == 1 and "conflicting" in bad[0][1]
    assert get(tmp_path / "new", lambda url: body if url.endswith("2.zip") else None)["failed"] == 1
    assert not list((tmp_path / "new").iterdir())


def test_zero_close_flag_and_actions_equivalence(tmp_path):
    for i, close in enumerate([10, 0, 11], 1):
        text = f"İŞLEM KODU;KAPANIŞ FİYATI\nCODE;CLOSE\nSYNTH.E;{close}\n"
        save(tmp_path, 1, zip_bytes("quotes.csv", text.encode()), f"2021020{i}")
    rows = daily(tmp_path)
    assert rows.close.isna().tolist() == [False, True, False]
    assert rows.zero_close.tolist() == [False, True, False]
    items = pd.DataFrame([[2020, 4, 100, 0]], columns=["year", "quarter", "paid_in_capital", "ytd_dividends_paid"])
    actual, _ = actions.adjust_firm(rows, items)
    old, _ = actions.adjust_firm(rows.assign(close=[10, 0, 11]), items)
    pd.testing.assert_frame_equal(actual, old, check_dtype=False)
    assert actual.ret.iloc[-1] == pytest.approx(0.1)


def test_zero_excel_close_does_not_match_an_untraded_first_session(tmp_path):
    save(tmp_path, 1, book([*AM[:5], 0, *AM[6:]]))
    save(tmp_path, 2, book([PM[0], 0, *PM[2:5], 0, *PM[6:]]))
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row.zero_close and pd.isna(row.close)
    assert row[MERGED].isna().all() and row.session_issue == "session_mismatch"


@pytest.mark.parametrize("day", ["20151130", "20160104", "20200504"])
def test_csv_period_is_one_daily_file(tmp_path, day):
    calls = []

    def fetch(url):
        calls.append(url[-5])
        return CSV

    assert get(tmp_path, fetch, day)["downloaded"] == 1
    assert calls == ["1"]
    row = daily(tmp_path).loc["AAAAA.E"]
    assert row[MERGED].tolist() == [10, 10.1, 9.9, 10.5, 1_000_000, 97560]
    assert row.vwap == 10.25 and row.close == 10.4


@pytest.mark.parametrize("age", [0, 6])
def test_recent_404_is_retryable_even_with_old_missing_entry(tmp_path, monkeypatch, age):
    class Today(date):
        @classmethod
        def today(cls):
            return date(2025, 2, 5)

    monkeypatch.setattr(bulletin, "date", Today)
    day = (Today.today() - timedelta(days=age)).strftime("%Y%m%d")
    missing = tmp_path / "missing.txt"
    if age:
        missing.write_text(f"20200101\n{day}\n")
    assert get(tmp_path, lambda _: None, day)["missing"] == 1
    assert not missing.exists() or day not in missing.read_text().split()
    assert get(tmp_path, lambda _: CSV, day)["downloaded"] == 1
    if age:
        assert missing.read_text().split() == ["20200101"]


@pytest.mark.parametrize("change", ["mtime", "size"])
def test_verified_cache_skips_parsing_until_file_changes(tmp_path, monkeypatch, change):
    day = "20200102"
    path = save(tmp_path, 1, CSV, day)
    calls = []
    read = bulletin._read_bulletin_member

    def spy(archive):
        calls.append(archive.filename)
        return read(archive)

    monkeypatch.setattr(bulletin, "_read_bulletin_member", spy)
    assert get(tmp_path, no_fetch, day)["skipped"] == 1
    assert get(tmp_path, no_fetch, day)["skipped"] == 1 and len(calls) == 1
    stamp = path.stat().st_mtime_ns
    if change == "size":
        path.write_bytes(b"bad")
        os.utime(path, ns=(stamp, stamp))
        assert get(tmp_path, lambda _: CSV, day)["downloaded"] == 1
    else:
        os.utime(path, ns=(stamp, stamp + 2_000_000_000))
        assert get(tmp_path, no_fetch, day)["skipped"] == 1
    assert len(calls) >= 2


def test_d1_7_parse_dir_prefers_merged_or_second_session_close_not_first(tmp_path):
    day = "20150515"
    save(tmp_path, 1, book(AM, ["DIFF.E", 9, 10, 8, 12, 11, 300, 30, 10]), day)
    save(tmp_path, 2, book(PM, ["DIFF.E", 10, 11, 10, 15, 13, 260, 20, 13, 11.5]), day)
    rows = daily(tmp_path)
    assert rows.loc["SYNTH.E", "close"] == 13
    assert rows.loc["SYNTH.E", MERGED].tolist() == [9, 10, 8, 15, 560, 50]
    assert rows.loc["DIFF.E", "close"] == 13
    assert rows.loc["DIFF.E", "vwap"] == pytest.approx(11.5)
    assert rows.loc["DIFF.E", MERGED].isna().all()
    assert rows.loc["DIFF.E", "session_issue"] == "session_mismatch"


def test_d1_9_cp1254_csv_and_invalid_encoding(tmp_path):
    cp1254_text = (
        "İŞLEM KODU;ÖNCEKİ KAPANIŞ FİYATI;AÇILIŞ FİYATI;KAPANIŞ FİYATI;A.O.F;TOPLAM İŞLEM HACMİ;TOPLAM İŞLEM ADEDİ\n"
        "CODE;PREV;OPEN;CLOSE;VWAP;VALUE;VOLUME\n"
        "SYNTH.E;10,00;10,20;10,50;10,30;103000;10000\n"
    )
    body = zip_bytes("quotes.csv", cp1254_text.encode("cp1254"))
    assert get(tmp_path, lambda _: body, "20200102")["downloaded"] == 1
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row.prev == pytest.approx(10.0) and row.open == pytest.approx(10.2) and row.close == pytest.approx(10.5)
    assert row.vwap == pytest.approx(10.3) and row.value == 103000 and row.volume == 10000

    # Bytes invalid in both UTF-8 and cp1254 must fail closed rather than decode with replacement characters.
    bad = zip_bytes("quotes.csv", b"ISLEM KODU;KAPANIS FIYATI\nCODE;CLOSE\n\x81\x8d\x8f;10,00\n")
    bad_dir = tmp_path / "bad_enc"
    assert get(bad_dir, lambda _: bad, "20200102")["failed"] == 1
    assert not list(bad_dir.iterdir())


def test_d1_9_bulten_toplami_only_csv_is_rejected(tmp_path):
    header = "İŞLEM KODU;KAPANIŞ FİYATI\nCODE;CLOSE\n"
    only_total = zip_bytes("quotes.csv", (header + "BÜLTEN TOPLAMI;0\nbülten toplamı:;0\n").encode("utf-8"))
    assert get(tmp_path, lambda _: only_total, "20200102")["failed"] == 1
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="no instrument rows"):
        direct = tmp_path / "direct"
        direct.mkdir()
        path = save(direct, 1, only_total, "20200102")
        bulletin.parse_zip(path)

    with_row = zip_bytes("quotes.csv", (header + "SYNTH.E;12,50\nBÜLTEN TOPLAMI;0\n").encode("utf-8"))
    assert get(tmp_path, lambda _: with_row, "20200102")["downloaded"] == 1
    assert daily(tmp_path).loc["SYNTH.E", "close"] == pytest.approx(12.5)


def test_d1_10_nfd_headers_and_totals_in_excel_and_csv(tmp_path):
    nfd_csv = (
        "I\u0307S\u0327LEM KODU;O\u0308NCEKI\u0307 KAPANIS\u0327 FI\u0307YATI;AC\u0327ILIS\u0327 FI\u0307YATI;KAPANIS\u0327 FI\u0307YATI\n"
        "CODE;PREV;OPEN;CLOSE\n"
        "SYNTH.E;10,00;10,40;10,80\n"
    )
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    save(csv_dir, 1, zip_bytes("quotes.csv", nfd_csv.encode("utf-8")), "20200102")
    row = daily(csv_dir).loc["SYNTH.E"]
    assert row.prev == pytest.approx(10.0) and row.open == pytest.approx(10.4) and row.close == pytest.approx(10.8)

    nfd_total_only = (
        "I\u0307S\u0327LEM KODU;KAPANIS\u0327 FI\u0307YATI\nCODE;CLOSE\n"
        "BU\u0308LTEN TOPLAMI;0\n"
    )
    assert get(tmp_path / "nfd_tot", lambda _: zip_bytes("q.csv", nfd_total_only.encode("utf-8")), "20200102")["failed"] == 1

    nfd_header = [
        "I\u0307S\u0327LEM KODU", "O\u0308NCEKI\u0307 KAPANIS\u0327", "AC\u0327ILIS\u0327 FI\u0307YATI",
        "EN DU\u0308S\u0327U\u0308K", "EN YU\u0308KSEK", "KAPANIS\u0327 FI\u0307YATI",
        "TOPLAM I\u0307S\u0327LEM HACMI\u0307", "TOPLAM I\u0307S\u0327LEM MI\u0307KTARI",
        "AG\u0306IRLIKLI ORTALAMA FI\u0307YAT", "GU\u0308NLU\u0308K\nAG\u0306IRLIKLI ORTALAMA FI\u0307YAT",
    ]
    xls_dir = tmp_path / "xls"
    xls_dir.mkdir()
    save(xls_dir, 1, zip_bytes("q1.xlsx", xlsx_bytes([nfd_header[:len(AM)], AM])), KEY)
    save(xls_dir, 2, zip_bytes("q2.xlsx", xlsx_bytes([nfd_header, PM])), KEY)
    xrow = daily(xls_dir).loc["SYNTH.E"]
    assert xrow[MERGED].tolist() == [9, 10, 8, 15, 560, 50]
    assert xrow.close == 13 and xrow.vwap == pytest.approx(11.2)


def test_d1_13_invalid_second_session_still_tries_first_session(tmp_path):
    calls = []
    bad_pm = zip_bytes("bad.xlsx", b"not a workbook")

    def fetch(url):
        calls.append(url[-5])
        return bad_pm if url.endswith("2.zip") else book(AM)

    assert get(tmp_path, fetch)["downloaded"] == 1
    assert calls == ["2", "1"]
    assert (tmp_path / f"thb{KEY}1.zip").exists() and not (tmp_path / f"thb{KEY}2.zip").exists()
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[[*MERGED, "close", "vwap"]].isna().all()
    assert row.session_issue == "missing_second_session"
    # On retry, session 1 stays cached and only session 2 is requested again.
    retry_calls = []

    def retry_fetch(url):
        retry_calls.append(url[-5])
        return book(PM) if url.endswith("2.zip") else no_fetch(url)

    assert get(tmp_path, retry_fetch)["downloaded"] == 1
    assert retry_calls == ["2"]
    assert daily(tmp_path).loc["SYNTH.E", "close"] == 13

