"""Independent A6/A7 acceptance variants. Every source, amount and archive is synthetic."""
import io
import zipfile
from html import escape
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bistpanel import bulletin, cli, panel
from bistpanel.kap import html, items, legacy

from .conftest import CSV_BULLETIN, xlsx_bytes

U = "Sunum Para Birimi"
B = ("", "Finansal Durum Tablosu")
I = ("", "Kar veya Zarar Tablosu")
C = ("", "Nakit Akış Tablosu")
P = "Esas Faaliyet Kârı (Zararı)"
CF = "İşletme Faaliyetlerinden Nakit Akışları"
ASSETS = ("", "TOPLAM VARLIKLAR", "", "180", "90")


def row(*v):
    return "<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in v) + "</tr>"


def tab(*rows):
    return "<table>" + "".join(rows) + "</table>"


def read(*tabs):
    return html.parse_bytes(("<html><body>" + "".join(tabs) + "</body></html>").encode(), "FICT_331_2024_4.xls")


@pytest.mark.parametrize("declaration", [("", U, "USD"), ("SUNUM PARA BİRİMİ:", "EUR")])
def test_a6_foreign_declaration_variants_do_not_inherit_prior_thousands(declaration):
    t = tab(row(U, "Bin TL"), row(*B), row(*ASSETS), row(*C), row(*declaration), row("", CF, "", "2", "1"))
    try:
        d = read(t).set_index("label")
    except ValueError:
        return
    assert d.loc["TOPLAM VARLIKLAR", "current"] == 180_000
    assert d.loc[CF, ["current", "previous", "verified_current_tl", "verified_previous_tl"]].isna().all()


def test_a6_valid_reported_zero_under_local_tl_and_second_table_is_preserved():
    t = tab(row(U, "Bin TL"), row(*B), row(*ASSETS))
    c = tab(row(*C), row(U, "TL"), row("", CF, "", "0", "11"))
    d = read(t, c).set_index("label")
    assert d.loc["TOPLAM VARLIKLAR", "current"] == 180_000
    assert d.loc[CF, ["current", "previous", "verified_current_tl", "verified_previous_tl"]].tolist() == [0, 11, 0, 11]


def test_a6_abbreviated_spanning_header_never_reads_last_year_as_this_year():
    hdr = "<tr><th colspan='2'>Kalem</th><th>Dipnot</th><th>Önceki Dönem</th><th>Cari Dönem</th></tr>"
    try:
        d = read(tab(row(*B), row(U, "TL"), hdr, row("", "TOPLAM VARLIKLAR", "", "31", "89")))
        f = panel.quarterly_panel(items.from_html(d))
    except ValueError:
        return
    assert f.empty or pd.isna(f.total_assets.item()) or f.total_assets.item() == 89


@pytest.mark.parametrize(("start", "want"), [("01.07.2024", None), ("01.01.2024", 369)])
def test_a6_explicit_duration_is_not_inferred_from_q4_filename(start, want):
    hdr = row("", "Kalem", "Dipnot", f"Cari Dönem {start} - 31.12.2024", "Önceki Dönem 01.01.2023 - 31.12.2023")
    t = tab(row(U, "TL"), row(*B), row(*ASSETS), row(*I), hdr, row("", "Hasılat", "", "369", "230"))
    try:
        f = panel.quarterly_panel(items.from_html(read(t)))
    except ValueError:
        if want is None:
            return
        raise
    assert pd.isna(f.ttm_revenue.item()) if want is None else f.ttm_revenue.item() == want


def _fil(nid, sale, scope, published=None, **kw):
    return {**dict.fromkeys(items.ITEMS, np.nan), "code": "FICT", "year": 2024, "quarter": 1,
            "source": "kap_legacy", "source_file": f"fixture-{nid}", "notification_id": nid,
            "statement_type": scope, "published": published, "total_assets": 100., "ytd_revenue": sale,
            "unit_to_tl": 1., **kw}


def test_a6_existing_zoned_publication_in_row_cannot_be_retimed_by_map():
    a = _fil(11, 12., "Solo", published_at="2024-04-20T09:00:00Z")
    b = _fil(12, 90., "Solo", published_at="2024-04-20T12:30:00Z")
    # 12:30 UTC is 15:30 in Istanbul, after the 15:00 cutoff; extern map claims 14:30.
    times = {11: "2024-04-20T12:00:00+03:00", 12: "2024-04-20T14:30:00+03:00"}
    try:
        x = panel.quarterly_panel_as_of(pd.DataFrame([b, a]), times, "2024-04-20T15:00:00+03:00")
    except ValueError:
        return
    assert x.empty or pd.isna(x.q_revenue.item()) or x.q_revenue.item() == 12


def test_a6_same_instant_in_different_zones_is_not_a_timestamp_conflict():
    a = _fil(11, 12., "Solo", "20.04.2024 12:00:00")
    b = _fil(12, 90., "Solo", "20.04.2024 15:30:00")
    times = {11: "2024-04-20T09:00:00Z", 12: "2024-04-20T12:30:00Z"}
    out = [panel.quarterly_panel_as_of(pd.DataFrame([b, a]), times, cut) for cut in
           ("2024-04-20T15:29:59.999999+03:00", "2024-04-20T15:30:00+03:00")]
    assert [x.q_revenue.item() for x in out] == [12., 90.]


def test_a6_same_local_scale_repeated_in_equivalent_notation():
    d = read(tab(row(*B), row(U, "Bin TL"), row(*ASSETS), row(U, "1.000 TRY"), row("", "Nakit ve Benzerleri", "", "(2)", "0"))).set_index("label")
    assert d.loc["TOPLAM VARLIKLAR", ["current", "previous"]].tolist() == [180_000, 90_000]
    assert d.loc["Nakit ve Benzerleri", ["current", "previous"]].tolist() == [-2_000, 0]


def test_a6_adjacent_legacy_declaration_matches_reversed_physical_columns():
    rows = [["KURGU / FICT , 2013/Yıllık [Konsolide] 03.03.2014 12:00:00"], ["Bilanço"],
            ["Raporlama Birimi", "USD", "Milyon TL"], ["", "Önceki Dönem", "Cari Dönem"], ["TOPLAM VARLIKLAR", 3, 2]]
    d = legacy.parse_bytes(xlsx_bytes(rows), "MT_FICT.xls").set_index("label")
    assert d.loc["TOPLAM VARLIKLAR", "current"] == 2_000_000 and pd.isna(d.loc["TOPLAM VARLIKLAR", "previous"])


def test_a6_revisions_do_not_become_two_scopes_merely_by_turkish_casing():
    a = _fil(11, 12., "Konsolide", "20.04.2024 12:00:00")
    b = _fil(12, 90., "KONSOLİDE", "20.04.2024 12:00:01")
    times = {11: "2024-04-20T09:00:00Z", 12: "2024-04-20T09:00:01Z"}
    d = panel.quarterly_panel_as_of(pd.DataFrame([b, a]), times, times[12])
    assert d.q_revenue.item() == 90


def archive(*members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, payload in members:
            z.writestr(name, payload)
    return buf.getvalue()


def _download(dest, body):
    return bulletin.download("2024-04-25", "2024-04-25", dest, 0, 0, fetch=lambda _: body)


def test_a7_nested_csv_behind_readme_is_downloadable_and_parseable(tmp_path):
    body = archive(("README.txt", b"synthetic manifest"), ("files/", b""),
                   ("files/sample.CSV", CSV_BULLETIN.encode()))
    assert _download(tmp_path, body)["downloaded"] == 1
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and set(rows.loc[rows.code.isin(["AAAAA.E", "BBBBB.E"]), "close"]) == {10.4, 4.9}


@pytest.mark.parametrize("body", [archive(), archive(("README.txt", b"no bulletin")), archive(("quotes.csv", b"")), archive(("quotes.xls", b"not a workbook"))])
def test_a7_missing_or_zero_payload_is_retryable_not_a_negative_cache(tmp_path, body):
    first = _download(tmp_path, body)
    assert first["failed"] == 1 and not (tmp_path / "missing.txt").exists()
    assert not list(tmp_path.glob("*.zip"))
    assert _download(tmp_path, archive(("quotes.csv", CSV_BULLETIN.encode())))["downloaded"] == 1


def test_a7_existing_memberless_cache_cannot_shadow_real_next_fetch(tmp_path):
    (tmp_path / "thb202404251.zip").write_bytes(archive())
    assert _download(tmp_path, archive(("quotes.csv", CSV_BULLETIN.encode())))["downloaded"] == 1
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and not rows.empty


def test_a7_csv_whose_only_bytes_are_whitespace_does_not_freeze_the_day(tmp_path):
    bad = archive(("quotes.csv", b"  \r\n \t "))
    good = archive(("quotes.csv", CSV_BULLETIN.encode()))
    first, second = _download(tmp_path, bad), _download(tmp_path, good)
    assert first["downloaded"] == 0 and second["downloaded"] == 1
    rows, errors = bulletin.parse_dir(tmp_path)
    assert not errors and not rows.empty and not Path(tmp_path, "missing.txt").exists()


def test_a7_real_workbook_fixture_preserves_duplicate_free_prices(tmp_path):
    xlsx = xlsx_bytes([["İŞLEM KODU", "KAPANIŞ FİYATI"], ["ZZZZZ.E", 12.5]], sheet="SENTETIK")
    assert _download(tmp_path, archive(("quotes.xlsx", xlsx)))["downloaded"] == 1
    frame, errors = bulletin.parse_dir(tmp_path)
    assert not errors and frame[["code", "close"]].values.tolist() == [["ZZZZZ.E", 12.5]]


def test_a7_sheet_name_alone_cannot_cache_a_blank_workbook(tmp_path):
    empty = archive(("quotes.xlsx", xlsx_bytes([], sheet="SENTETIK")))
    good = archive(("quotes.csv", CSV_BULLETIN.encode()))
    first, later = _download(tmp_path, empty), _download(tmp_path, good)
    assert (first["downloaded"], later["downloaded"]) == (0, 1)


def test_a7_solitary_valid_bulletin_is_not_hidden_by_a_csv_manifest(tmp_path):
    body = archive(("schema.csv", b"field;description\nqty;units"), ("thb202404251.csv", CSV_BULLETIN.encode()))
    assert _download(tmp_path, body)["downloaded"] == 1
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and rows.loc[rows.code.eq("AAAAA.E"), "close"].item() == 10.4


def test_a7_invalid_old_session_does_not_poison_recovered_alternate_cli(tmp_path):
    (tmp_path / "thb202404251.zip").write_bytes(archive())
    good = archive(("daily.csv", CSV_BULLETIN.encode()))
    # New fetch of session 1 = affirmative absence; valid session 2 then arrives.
    responses = iter([None, good])
    result = bulletin.download("2024-04-25", "2024-04-25", tmp_path, 0, 0, fetch=lambda _: next(responses))
    assert result["downloaded"] == 1 and not (tmp_path / "missing.txt").exists()
    out = tmp_path / "verified.csv"
    assert cli.main(["bulletin-parse", str(tmp_path), "-o", str(out)]) == 0
    assert pd.read_csv(out).loc[lambda d: d.code.eq("AAAAA.E"), "close"].item() == 10.4


def test_a6_identical_subsecond_publication_evidence_is_not_a_conflict():
    # Both native fields and the external map name exactly the same instant.
    local = "2024-04-20T15:30:00.125000+03:00"
    utc = "2024-04-20T12:30:00.125000Z"
    a = _fil(15, 73., "Solo", local, published_at=utc)
    at = panel.quarterly_panel_as_of(pd.DataFrame([a]), {15: utc}, local)
    assert at.q_revenue.item() == 73.


def test_a7_total_line_without_any_instrument_is_not_a_positive_cache(tmp_path):
    # Normal two-line bulletin heading, followed only by the aggregate footer (no instrument).
    footer_only = "İŞLEM KODU;KAPANIŞ FİYATI\nTRADE CODE;CLOSE\nTOPLAM;0\n".encode()
    first = _download(tmp_path, archive(("quotes.csv", footer_only)))
    second = _download(tmp_path, archive(("quotes.csv", CSV_BULLETIN.encode())))
    assert (first["downloaded"], second["downloaded"]) == (0, 1)
