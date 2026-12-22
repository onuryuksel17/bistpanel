"""Synthetic trading days. No network or exchange data."""
import io
import json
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
    assert get(tmp_path, lambda url: book(PM) if url.endswith("2.zip") else first)["downloaded" if first is None else "failed"] == 1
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
def test_a_day_without_second_session_file_stays_missing_and_is_asked_for_again(tmp_path, second):
    # K46: neither a 404 nor an announcement turns the first session into the day.
    assert get(tmp_path, lambda url: second if url.endswith("2.zip") else book(AM))["downloaded" if second is None else "failed"] == 1
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[[*MERGED, "close", "vwap", "vwap_source"]].isna().all()
    assert row.session_issue == "missing_second_session" and not row.zero_close
    calls = []
    # A 404 is the server's answer; anything else is a failure worth an error exit.
    assert get(tmp_path, lambda url: calls.append(url[-5]) or second)["skipped" if second is None else "failed"] == 1
    assert calls == ["2"] and not (tmp_path / "missing.txt").exists()
    assert get(tmp_path, lambda url: book(PM))["downloaded"] == 1
    assert daily(tmp_path).loc["SYNTH.E", MERGED].tolist() == [9, 10, 8, 15, 560, 50]


def test_notice_instead_of_second_session_via_default_fetch(tmp_path, monkeypatch):
    calls = []
    notice = zip_bytes("note.xls", xlsx_bytes([["2. seans yapılmamıştır"]]))

    def open_url(req, **kwargs):
        calls.append(req.full_url[-5])
        return io.BytesIO(notice if calls[-1] == "2" else book(AM))

    monkeypatch.setattr(bulletin.urllib.request, "urlopen", open_url)
    waits = []
    monkeypatch.setattr(bulletin.time, "sleep", waits.append)
    result = bulletin.download("20120302", "20120302", tmp_path)
    # A readable answer without quotes is final for this run: no repeated requests, no long waits.
    assert result["failed"] == 1 and calls == ["2", "1"] and max(waits) <= 2
    assert daily(tmp_path).loc["SYNTH.E", "session_issue"] == "missing_second_session"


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

    assert get(tmp_path, fetch)["failed"] == 1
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


@pytest.mark.parametrize("msg", [
    "İkinci seans iptal edilmemiştir.",
    "2. seans iptal edilirse ayrıca duyurulacaktır.",
    "İkinci seans iptal edilirse yapılmayacaktır.",
])
def test_tur2_b1_non_cancellation_or_conditional_notice_does_not_confirm_single_session(tmp_path, msg):
    notice = zip_bytes("note.xlsx", xlsx_bytes([[msg]]))
    assert get(tmp_path, lambda url: notice if url.endswith("2.zip") else book(AM))["failed"] == 1
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[[*MERGED, "close", "vwap"]].isna().all()
    assert row.session_issue == "missing_second_session"
    calls = []
    assert get(tmp_path, lambda url: calls.append(url[-5]) or book(PM))["downloaded"] == 1
    assert calls == ["2"]
    assert daily(tmp_path).loc["SYNTH.E", "close"] == 13


@pytest.mark.parametrize("after", ["removed", "corrupt"])
def test_a_lost_second_session_never_leaves_the_first_one_as_the_day(tmp_path, after):
    assert get(tmp_path, lambda url: None if url.endswith("2.zip") else book(AM))["downloaded"] == 1
    assert pd.isna(daily(tmp_path).loc["SYNTH.E", "close"])
    pm_path = save(tmp_path, 2, book(PM))
    assert get(tmp_path, no_fetch)["skipped"] == 1
    assert daily(tmp_path).loc["SYNTH.E", "close"] == 13

    if after == "removed":
        pm_path.unlink()
    else:
        pm_path.write_bytes(b"corrupt")
    rows, bad = bulletin.parse_dir(tmp_path)
    row = rows.set_index("code").loc["SYNTH.E"]
    assert row[[*MERGED, "close", "vwap"]].isna().all()
    assert row.session_issue == "missing_second_session"
    if after == "corrupt":
        assert len(bad) == 1
    calls = []
    assert get(tmp_path, lambda url: calls.append(url[-5]) or book(PM))["downloaded"] == 1
    assert calls == ["2"]
    assert daily(tmp_path).loc["SYNTH.E", "close"] == 13


@pytest.mark.parametrize(("c1", "p2"), [(20000.00, 20000.01), ("Infinity", "inf")])
def test_tur2_b3_strict_finite_price_continuity(tmp_path, c1, p2):
    save(tmp_path, 1, book([*AM[:5], c1, *AM[6:]]))
    save(tmp_path, 2, book([PM[0], p2, *PM[2:]]))
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[MERGED].isna().all()
    assert row.session_issue == "session_mismatch"


@pytest.mark.parametrize(("idx", "field"), [(4, "high"), (6, "value"), (7, "volume")])
def test_tur2_b4_nonfinite_numeric_values_become_na_without_hiding_close_or_vwap(tmp_path, idx, field):
    pm = PM.copy()
    pm[idx] = "Infinity"
    save(tmp_path, 1, book(AM))
    save(tmp_path, 2, book(pm))
    row = daily(tmp_path).loc["SYNTH.E"]
    assert pd.isna(row[field])
    assert row.close == 13 and row.vwap == pytest.approx(11.2)


@pytest.mark.parametrize(("v1", "v2"), [(1_000_000_000, 1_000_000_001), (20, "metin"), (20, "Infinity")])
def test_tur2_b5_duplicate_sheet_exact_tolerance_and_nonempty_unparseable_conflict(tmp_path, v1, v2):
    wb = Workbook()
    ws = wb.active
    ws.title = "N2- 1 (2)"
    ws.append(HEADER)
    ws.append([*PM[:7], v2, *PM[8:]])
    ws = wb.create_sheet("N2- 1")
    ws.append(HEADER)
    ws.append([*PM[:7], v1, *PM[8:]])
    out = io.BytesIO()
    wb.save(out)
    path = save(tmp_path, 2, zip_bytes("dup.xlsx", out.getvalue()))
    with pytest.raises(ValueError, match="conflicting"):
        bulletin.parse_zip(path)


@pytest.mark.parametrize("entry", ["bytes", "zip", "dir"])
def test_tur2_b6_csv_totals_filtered_everywhere_preserving_nonequity(tmp_path, entry):
    text = (
        "İŞLEM KODU;KAPANIŞ FİYATI;A.O.F;TOPLAM İŞLEM HACMİ;TOPLAM İŞLEM ADEDİ\n"
        "CODE;CLOSE;VWAP;VALUE;VOLUME\n"
        "SYNTH.E;10,50;10,25;10250;1000\n"
        "BÜLTEN TOPLAMI:;99,00;99,00;99999;9999\n"
        "ARA TOPLAM;88,00;88,00;88888;8888\n"
        "OPT.F1;2,50;2,40;2400;1000\n"
    )
    raw = text.encode("cp1254")
    path = save(tmp_path, 1, zip_bytes("q.csv", raw), "20200102")
    if entry == "bytes":
        df = bulletin.parse_bytes(raw, "q.csv", "2020-01-02")
    elif entry == "zip":
        df = bulletin.parse_zip(path)
    else:
        df, bad = bulletin.parse_dir(tmp_path)
        assert not bad
    assert df["code"].tolist() == ["SYNTH.E", "OPT.F1"]


def test_tur2_k6b_1_traded_first_session_untraded_second_session_uses_first_session(tmp_path):
    s2_untraded = ["SYNTH.E", 11, 0, 0, 0, 0, 0, 0, 0, 0]
    save(tmp_path, 1, book(AM))
    save(tmp_path, 2, book(s2_untraded))
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row[MERGED].tolist() == [9, 10, 8, 12, 300, 30]
    assert row.close == 11 and not row.zero_close
    assert pd.isna(row.vwap) and pd.isna(row.vwap_source)  # only a session average is printed
    assert pd.isna(row.session_issue)


def test_tur2_k6b_2_abbreviated_daily_vwap_header_recognized(tmp_path):
    abbr_header = [*HEADER[:-1], "G.AĞIRLIKLI ORTALAMA FİYAT"]
    save(tmp_path, 1, zip_bytes("s1.xlsx", xlsx_bytes([abbr_header[:len(AM)], AM])))
    save(tmp_path, 2, zip_bytes("s2.xlsx", xlsx_bytes([abbr_header, PM])))
    row = daily(tmp_path).loc["SYNTH.E"]
    assert row.vwap == pytest.approx(11.2)
    assert row.vwap_source == "official"


def test_tur2_k6b_3_watchlist_w2_only_sheet_promoted_when_s1_is_valid(tmp_path):
    wb1 = Workbook()
    ws1 = wb1.active
    ws1.title = "N1- 1"
    ws1.append(HEADER[:len(AM)])
    ws1.append(AM)
    out1 = io.BytesIO()
    wb1.save(out1)

    wb2 = Workbook()
    ws2 = wb2.active
    ws2.title = "N2- 1"
    ws2.append(HEADER)
    ws2.append(PM)
    ws2.append(["OTHER.E", 5, 5, 4.9, 5.2, 5.1, 100, 20, 5.0, 5.0])
    ws_w = wb2.create_sheet("W2- 1")
    ws_w.append(HEADER)
    ws_w.append(["WATCH.E", 2.0, 2.05, 1.95, 2.15, 2.10, 205, 100, 2.05, 2.05])
    out2 = io.BytesIO()
    wb2.save(out2)

    save(tmp_path, 1, zip_bytes("s1.xlsx", out1.getvalue()))
    save(tmp_path, 2, zip_bytes("s2.xlsx", out2.getvalue()))
    rows = daily(tmp_path)
    watch = rows.loc["WATCH.E"]
    assert watch[MERGED].tolist() == [2.0, 2.05, 1.95, 2.15, 205, 100]
    assert watch.close == pytest.approx(2.10) and watch.vwap == pytest.approx(2.05)
    assert pd.isna(watch.session_issue)
    # Regular non-W2 sheet missing from session 1 still fails closed.
    assert rows.loc["OTHER.E", "session_issue"] == "missing_first_session"
    assert rows.loc["OTHER.E", MERGED].isna().all()


def test_tur2_k6b_4_untraded_first_session_preserves_second_session_or_both_untraded(tmp_path):
    s1_untraded_a = ["SYNTH.E", 10, 0, 0, 0, 0, 0, 0, 0]
    s2_traded_a = ["SYNTH.E", 10, 10.2, 10.0, 10.6, 10.5, 520, 50, 10.4, 10.4]
    s1_untraded_b = ["QUIET.E", 7.5, 0, 0, 0, 0, 0, 0, 0]
    s2_untraded_b = ["QUIET.E", 7.5, 0, 0, 0, 0, 0, 0, 0, 0]
    s1_untraded_bad = ["MISM.E", 7.5, 0, 0, 0, 0, 0, 0, 0]
    s2_traded_bad = ["MISM.E", 8.0, 8.1, 8.0, 8.2, 8.2, 162, 20, 8.1, 8.1]
    save(tmp_path, 1, book(s1_untraded_a, s1_untraded_b, s1_untraded_bad))
    save(tmp_path, 2, book(s2_traded_a, s2_untraded_b, s2_traded_bad))
    rows = daily(tmp_path)

    a = rows.loc["SYNTH.E"]
    assert a[MERGED].tolist() == [10, 10.2, 10.0, 10.6, 520, 50]
    assert a.close == pytest.approx(10.5) and a.vwap == pytest.approx(10.4)
    assert pd.isna(a.session_issue)

    q = rows.loc["QUIET.E"]
    assert q.prev == pytest.approx(7.5) and q.value == 0 and q.volume == 0
    assert q[["open", "low", "high", "close", "vwap"]].isna().all()
    assert bool(q.zero_close) and pd.isna(q.session_issue)

    bad = rows.loc["MISM.E"]
    assert bad[MERGED].isna().all() and bad.session_issue == "session_mismatch"


def test_tur2_k6b_5_untraded_csv_prices_zero_become_na(tmp_path):
    text = (
        "İŞLEM KODU;ÖNCEKİ KAPANIŞ FİYATI;AÇILIŞ FİYATI;EN DÜŞÜK FİYAT;EN YÜKSEK FİYAT;KAPANIŞ FİYATI;A.O.F;TOPLAM İŞLEM HACMİ;TOPLAM İŞLEM ADEDİ\n"
        "CODE;PREV;OPEN;LOW;HIGH;CLOSE;VWAP;VALUE;VOLUME\n"
        "IDLE.E;5,00;0;0;0;0;0;0;0\n"
    )
    save(tmp_path, 1, zip_bytes("q.csv", text.encode("utf-8")), "20230208")
    row = daily(tmp_path).loc["IDLE.E"]
    assert row.prev == pytest.approx(5.0)
    assert row[["open", "low", "high", "close", "vwap"]].isna().all()
    assert bool(row.zero_close) and row.value == 0 and row.volume == 0


def pair(folder, am, pm, day="20100315"):
    save(folder, 1, book(am), day)
    save(folder, 2, book(pm), day)
    return daily(folder).loc["SYNTH.E"]


UNTRADED = ["SYNTH.E", 11, 0, 0, 0, 0, 0, 0, 0]


def test_vwap_before_the_daily_column_is_computed_by_default_and_can_be_switched_off(tmp_path):
    row = pair(tmp_path, AM, PM[:-1])
    assert row.vwap == pytest.approx(560 / 50) and row.vwap_source == "computed"
    off = daily(tmp_path, compute_missing_vwap=False).loc["SYNTH.E"]
    assert pd.isna(off.vwap) and pd.isna(off.vwap_source) and off.close == 13


@pytest.mark.parametrize("am,pm,expected", [(AM, UNTRADED, 10), ([*UNTRADED[:1], 9, *UNTRADED[2:]], [PM[0], 9, *PM[2:-1]], 13)])
def test_computed_vwap_covers_a_day_traded_in_one_of_two_sessions(tmp_path, am, pm, expected):
    row = pair(tmp_path, am, pm)
    assert row.vwap == expected and row.vwap_source == "computed" and pd.isna(row.session_issue)


@pytest.mark.parametrize("session,average,ok", [
    (1, 10.01, True), (1, 10.03, False), (1, 9.98, False), (2, 13.026, True), (2, 13.04, False), (2, None, False), (1, 0, False),
])
def test_computed_vwap_needs_every_session_to_reproduce_its_own_average(tmp_path, session, average, ok):
    am, pm = [*AM], [*PM[:-1]]
    (am if session == 1 else pm)[8] = average
    row = pair(tmp_path, am, pm)
    assert row.close == 13 and row.volume == 50 and pd.isna(row.session_issue)
    assert (row.vwap_source == "computed") if ok else (pd.isna(row.vwap) and pd.isna(row.vwap_source))


def test_computed_vwap_outside_the_day_range_is_withheld(tmp_path):
    am = ["SYNTH.E", 1.42, 1.42, 1.41, 1.42, 1.42, 140.2, 100, 1.41]
    pm = ["SYNTH.E", 1.42, 1.42, 1.41, 1.43, 1.42, 140.2, 100, 1.41]
    row = pair(tmp_path, am, pm)
    assert pd.isna(row.vwap) and pd.isna(row.vwap_source) and row.low == 1.41 and pd.isna(row.session_issue)


@pytest.mark.parametrize("day,source", [("20100429", "computed"), ("20100430", None), ("20120914", None)])
def test_computed_vwap_ends_where_the_official_column_starts(tmp_path, day, source):
    row = pair(tmp_path, AM, PM[:-1], day)
    assert (row.vwap_source == source) if source else pd.isna(row.vwap)


@pytest.mark.parametrize("cells,value,volume", [
    ({6: -260}, None, 50), ({7: -20}, 560, None), ({6: 0}, None, None), ({7: 0}, None, None), ({6: None}, None, 50),
])
def test_impossible_session_totals_do_not_enter_the_day(tmp_path, cells, value, volume):
    pm = [*PM]
    for i, v in cells.items():
        pm[i] = v
    row = pair(tmp_path, AM, pm, KEY)
    assert [None if pd.isna(v) else v for v in (row.value, row.volume)] == [value, volume]
    assert row.close == 13


def test_quotes_beside_zero_lots_are_not_prices_of_the_day(tmp_path):
    row = pair(tmp_path, AM, ["SYNTH.E", 11, 11, 2, 200, 11, 0, 0, 0, 10], KEY)
    assert row[MERGED].tolist() == [9, 10, 8, 12, 300, 30] and row.close == 11 and row.vwap == 10
    both = pair(tmp_path, UNTRADED, ["SYNTH.E", 11, 11, 2, 200, 11, 0, 0, 0, 10], KEY)
    assert both.session_issue == "untraded_quotes" and pd.isna(both.close) and pd.isna(both.vwap)


@pytest.mark.parametrize("day", [KEY, "20200102"])
def test_zero_previous_close_is_missing(tmp_path, day):
    if day == KEY:
        save(tmp_path, 1, book([AM[0], 0, *AM[2:]]))
        save(tmp_path, 2, book(PM))
    else:
        save(tmp_path, 1, zip_bytes("q.csv", "İŞLEM KODU;ÖNCEKİ KAPANIŞ FİYATI;KAPANIŞ FİYATI\nC;P;C\nSYNTH.E;0;13\n".encode()), day)
    row = daily(tmp_path).loc["SYNTH.E"]
    assert pd.isna(row.prev) and row.close == 13 and pd.isna(row.session_issue)


def sheets(*entries):
    wb = Workbook()
    wb.remove(wb.active)
    for name, *rows in entries:
        ws = wb.create_sheet(name)
        ws.append(HEADER)
        for r in rows:
            ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return zip_bytes("b.xlsx", out.getvalue())


WATCH = ["WATCH.E", *PM[1:]]


@pytest.mark.parametrize("w1,promoted", [("RIGHT.R", True), ("OTHER.E", False), (None, True)])
def test_a_first_session_watchlist_counts_only_with_shares_on_it(tmp_path, w1, promoted):
    first = [("N1- 1", [*AM, 10])] + ([("W1- 1", [w1, *AM[1:], 10])] if w1 else [])
    save(tmp_path, 1, sheets(*first))
    save(tmp_path, 2, sheets(("N2- 1", PM), ("W2- 1", WATCH)))
    row = daily(tmp_path).loc["WATCH.E"]
    if promoted:
        assert row[MERGED].tolist() == [11, 11, 10, 15, 260, 20] and row.close == 13 and pd.isna(row.session_issue)
    else:
        assert row[MERGED].isna().all() and row.session_issue == "missing_first_session" and row.close == 13


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("session", [1, 2])
def test_market_disagreement_withholds_only_that_share_in_any_sheet_order(tmp_path, reverse, session):
    base = AM + [10] if session == 1 else PM
    entries = [(f"N{session}- 1", base, ["TWIN.E", *base[1:]]), (f"W{session}- 1", ["TWIN.E", *base[1:7], 99, *base[8:]])]
    other = sheets(("N- 1", PM, ["TWIN.E", *PM[1:]])) if session == 1 else sheets(("N- 1", [*AM, 10], ["TWIN.E", *AM[1:], 10]))
    save(tmp_path, session, sheets(*entries[::-1 if reverse else 1]))
    save(tmp_path, 3 - session, other)
    with pytest.warns(UserWarning, match="TWIN.E"):
        rows = daily(tmp_path)
    assert rows.loc["SYNTH.E", "volume"] == 50 and pd.isna(rows.loc["SYNTH.E", "session_issue"])
    twin = rows.loc["TWIN.E"]
    assert twin[[*MERGED, "close", "vwap"]].isna().all() and twin.session_issue == "sheet_conflict"


@pytest.mark.parametrize("reverse", [False, True])
def test_equal_watchlist_and_ordinary_rows_count_once_but_do_not_prove_a_watchlist_share(tmp_path, reverse):
    save(tmp_path, 1, sheets(("N1- 1", [*AM, 10])))
    entries = [("W2- 1", WATCH), ("N2- 1", PM, WATCH)]
    save(tmp_path, 2, sheets(*entries[::-1 if reverse else 1]))
    row = daily(tmp_path).loc["WATCH.E"]
    assert row[MERGED].isna().all() and row.session_issue == "missing_first_session"


@pytest.mark.parametrize("w1_first", [False, True])
@pytest.mark.parametrize("cells", [{}, {6: 99}])
def test_a_share_on_both_first_session_markets_still_proves_the_watchlist_was_open(tmp_path, w1_first, cells):
    twin = [*AM, 10]
    for i, v in cells.items():
        twin[i] = v
    entries = [("N1- 1", [*AM, 10], ["TWIN.E", *AM[1:], 10]), ("W1- 1", ["TWIN.E", *twin[1:]])]
    save(tmp_path, 1, sheets(*entries[::-1 if w1_first else 1]))
    save(tmp_path, 2, sheets(("N2- 1", PM), ("W2- 1", WATCH)))
    row = daily(tmp_path).loc["WATCH.E"]
    assert row[MERGED].isna().all() and row.session_issue == "missing_first_session"


def test_first_session_workbook_under_the_second_name_is_rejected_and_requested_again(tmp_path):
    first = sheets(("N1- 1", [*AM, 10]), ("W1- 1", ["RIGHT.R", *AM[1:], 10]))
    assert get(tmp_path, lambda url: first)["failed"] == 1
    assert not (tmp_path / f"thb{KEY}2.zip").exists()
    path = save(tmp_path, 2, first)
    with pytest.raises(ValueError, match="other session"):
        bulletin.parse_zip(path)
    rows, bad = bulletin.parse_dir(tmp_path)
    assert rows.close.isna().all() and set(rows.session_issue) == {"missing_second_session"} and len(bad) == 1
    calls = []
    assert get(tmp_path, lambda url: calls.append(url[-5]) or sheets(("N2- 1", PM)))["downloaded"] == 1
    assert calls == ["2"] and daily(tmp_path).loc["SYNTH.E", "volume"] == 50


@pytest.mark.parametrize("session,extra", [(2, "N1- 1"), (2, "W1- 1"), (1, "N2- 1")])
def test_one_sheet_of_the_other_session_disqualifies_the_file(tmp_path, session, extra):
    flat = [AM[0], 11, *AM[2:], 10]
    save(tmp_path, 3 - session, sheets((f"N{3 - session}- 1", flat)))
    save(tmp_path, session, sheets((extra, flat), (f"N{session}- 1", ["OTHER.E", *PM[1:]])))
    rows, bad = bulletin.parse_dir(tmp_path)
    assert len(bad) == 1 and "other session" in bad[0][1]
    assert rows.set_index("code").loc["SYNTH.E", MERGED].isna().all() and rows.session_issue.notna().all()


def test_a_sheet_of_the_other_session_cannot_hide_behind_a_merged_copy(tmp_path):
    flat = [AM[0], 11, *AM[2:], 10]
    save(tmp_path, 1, sheets(("N1- 1", flat)))
    save(tmp_path, 2, sheets(("N2- 1", [AM[0], *[None] * 9], ["OTHER.E", *PM[1:]]), ("W1- 1", flat)))
    rows, bad = bulletin.parse_dir(tmp_path)
    assert "other session" in bad[0][1] and rows[MERGED].isna().all().all()


def test_a_rejected_sibling_does_not_block_the_right_file(tmp_path):
    second = sheets(("N2- 1", PM))
    save(tmp_path, 1, second)  # the second session under the first name
    assert get(tmp_path, lambda url: second if url.endswith("2.zip") else None)["downloaded"] == 1
    assert bulletin.parse_dir(tmp_path)[0].set_index("code").loc["SYNTH.E", "close"] == 13


@pytest.mark.parametrize("header", [["İŞLEM KODU", "BİLİNMEYEN"], ["GRUP KODU", *HEADER]])
def test_an_unreadable_first_session_watchlist_with_shares_was_still_open(tmp_path, header):
    wb = Workbook()
    ws = wb.active
    ws.title = "N1- 1"
    ws.append(HEADER)
    ws.append([*AM, 10])
    ws = wb.create_sheet("W1- 1")
    ws.append(header)
    ws.append([5, "WATCH.E", *PM[1:]] if len(header) > 2 else ["WATCH.E", 5])
    out = io.BytesIO()
    wb.save(out)
    save(tmp_path, 1, zip_bytes("b.xlsx", out.getvalue()))
    save(tmp_path, 2, sheets(("N2- 1", PM), ("W2- 1", WATCH)))
    assert daily(tmp_path).loc["WATCH.E", "session_issue"] == "missing_first_session"


def test_one_file_under_both_names_is_not_two_sessions(tmp_path):
    flat = [AM[0], 11, *AM[2:], 10]
    save(tmp_path, 1, book(flat))
    save(tmp_path, 2, book(flat))
    (tmp_path / f"thb{KEY}2.zip").write_bytes((tmp_path / f"thb{KEY}1.zip").read_bytes())
    rows, bad = bulletin.parse_dir(tmp_path)
    assert rows.close.isna().all() and rows.volume.isna().all() and "same file" in bad[0][1]


@pytest.mark.parametrize("name,close,errors", [(f"thb{KEY}.zip", None, 1), (f"thb{KEY}2_copy.zip", 13, 0)])
def test_only_a_file_naming_its_session_can_supply_it(tmp_path, name, close, errors):
    if close:
        save(tmp_path, 1, book(AM))
        save(tmp_path, 2, book(PM))
    (tmp_path / name).write_bytes(book([AM[0], *AM[1:], 10]))
    rows, bad = bulletin.parse_dir(tmp_path)
    assert len(bad) == errors and (rows.empty if close is None else rows.close.tolist() == [close])


def test_missing_list_yields_to_stored_files_and_damage_is_no_holiday(tmp_path):
    (tmp_path / "missing.txt").write_text(f"{KEY}\n")
    save(tmp_path, 1, book(AM))
    assert get(tmp_path, lambda url: book(PM))["downloaded"] == 1
    other = tmp_path / "damaged"
    other.mkdir()
    save(other, 2, b"damaged")
    assert get(other, lambda url: None)["failed"] == 1 and not (other / "missing.txt").exists()


@pytest.mark.parametrize("cells", [{4: None}, {5: None}, {6: -1}, {7: None}, {6: 0}])
def test_a_blank_or_impossible_cell_of_a_traded_session_is_named(tmp_path, cells):
    pm = [*PM]
    for i, v in cells.items():
        pm[i] = v
    assert pair(tmp_path, AM, pm, KEY).session_issue == "incomplete_session"


def test_quote_of_an_untraded_second_session_is_no_close_even_without_the_first(tmp_path):
    save(tmp_path, 2, book([PM[0], 11, 0, 0, 0, 99, 0, 0, 0, 0]))
    row = daily(tmp_path).loc["SYNTH.E"]
    assert pd.isna(row.close) and row.session_issue == "missing_first_session"


@pytest.mark.parametrize("old", [
    lambda name, st: {name: [st.st_size, st.st_mtime_ns, True]}, lambda name, st: {name: [st.st_size, st.st_mtime_ns]},
    lambda name, st: {"schema": 1, "files": {name: [st.st_size, st.st_mtime_ns]}}, lambda name, st: ["other"],
])
def test_records_of_another_cache_schema_are_verified_again(tmp_path, monkeypatch, old):
    path = save(tmp_path, 1, book(AM), "20120302")
    (tmp_path / bulletin._CACHE).write_text(json.dumps(old(path.name, path.stat())), encoding="utf-8")
    assert pd.isna(daily(tmp_path).loc["SYNTH.E", "close"])
    checked = []
    original = bulletin._zip_problem
    monkeypatch.setattr(bulletin, "_zip_problem", lambda value: checked.append(value) or original(value))
    calls = []
    assert get(tmp_path, lambda url: calls.append(url[-5]), "20120302")["skipped"] == 1
    assert calls == ["2"] and path in checked
    assert json.loads((tmp_path / bulletin._CACHE).read_text(encoding="utf-8"))["schema"] == 2
    assert daily(tmp_path).loc["SYNTH.E", "session_issue"] == "missing_second_session"
