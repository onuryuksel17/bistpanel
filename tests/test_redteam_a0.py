"""A0 financial regression oracles using only invented statements, filings and ZIPs.

These are ordinary assertions: known failures stay red until the source is fixed.
"""
import io
import zipfile
from html import escape
from urllib.error import HTTPError

import numpy as np
import pandas as pd
import pytest

from bistpanel import bulletin, cli, panel
from bistpanel.kap import html, items, legacy

from .conftest import CSV_BULLETIN, xlsx_bytes, zip_bytes

UNIT = "Sunum Para Birimi"
BAL = ("", "Finansal Durum Tablosu")
INC = ("", "Kar veya Zarar Tablosu")
ASSETS = ("", "TOPLAM VARLIKLAR", "", "10", "8")
SALES = ("", "Hasılat", "", "7", "6")


def table(*rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{escape(str(cell))}</td>" for cell in r) + "</tr>" for r in rows) + "</table>"


def parse(*parts, quarter=1):
    raw = ("<html><body>" + "".join(parts) + "</body></html>").encode()
    return html.parse_bytes(raw, f"FICT_701_2023_{quarter}.xls")


def test_uppercase_foreign_declaration_cancels_a_leading_tl_default():
    # Only the casing of the second local label differs; the amounts are explicitly USD.
    t = table((UNIT, "Bin TL"), BAL, ASSETS, INC, ("SUNUM PARA BİRİMİ", "USD"), SALES)
    try:
        f = parse(t).set_index("label")
    except ValueError:
        return  # a clearly rejected statement is safer than reporting USD as TL
    assert f.loc["TOPLAM VARLIKLAR", "current"] == 10_000
    assert f.loc["Hasılat", ["unit", "current", "previous"]].isna().all()


def test_explicit_previous_column_cannot_be_published_as_current_assets():
    hdr = ("", "Kalem", "Dipnot", "Önceki Dönem 31.12.2022", "Cari Dönem 31.03.2023")
    r = ("", "TOPLAM VARLIKLAR", "", "10", "160")
    t = table((UNIT, "TL"), BAL, hdr, r)
    try:
        f = panel.quarterly_panel(items.from_html(parse(t)))
    except ValueError:
        return  # explicit rejection of unsupported geometry is also financially safe
    assert f.empty or pd.isna(f.total_assets.item()) or f.total_assets.item() == 160


def test_explicit_six_month_interval_is_not_a_twelve_month_fy():
    hdr = ("", "Kalem", "Dipnot", "Cari Dönem 01.07.2023 - 31.12.2023", "Önceki Dönem 01.07.2022 - 31.12.2022")
    six_months = ("", "Hasılat", "", "150", "120")
    t = table((UNIT, "TL"), BAL, ASSETS, INC, hdr, six_months)
    try:
        f = panel.quarterly_panel(items.from_html(parse(t, quarter=4)))
    except ValueError:
        return
    assert f.empty or pd.isna(f.ttm_revenue.item())


def test_identical_unit_repeated_inside_section_does_not_erase_valid_rows():
    cash = ("", "Nakit ve Benzerleri", "", "3", "2")
    t = table(BAL, (UNIT, "Bin TL"), ASSETS, (UNIT, "Bin TL"), cash)
    f = parse(t).set_index("label")
    assert f.loc[["TOPLAM VARLIKLAR", "Nakit ve Benzerleri"], "current"].tolist() == [10_000, 3_000]


def test_non_numeric_marker_blank_and_footer_do_not_leak_units_across_tables():
    t1 = table((UNIT, "Bin TL"), BAL, ("", "", "", "", ""), ASSETS, (UNIT, "Milyon TL"))
    t2 = table(INC, ("", "Sayı değil", "", "-", "-"), SALES)
    f = parse(t1, t2).set_index("label")
    assert f.loc["TOPLAM VARLIKLAR", "current"] == 10_000
    assert f.loc["Hasılat", ["unit", "current", "previous"]].isna().all()


def test_same_table_scales_are_local_and_foreign_is_not_converted():
    t = table(BAL, (UNIT, "TL"), ASSETS, INC, (UNIT, "Bin TL"), SALES, ("", "Nakit Akış Tablosu"),
              (UNIT, "Bin USD"), ("", "Amortisman", "", "4", "3"))
    f = parse(t).set_index("label")
    assert f.loc["TOPLAM VARLIKLAR", "current"] == 10
    assert f.loc["Hasılat", "current"] == 7_000
    assert pd.isna(f.loc["Amortisman", "current"])


def _legacy(rows):
    head = ["KURGU / FICT , 2013/3 Aylık [Konsolide] 30.04.2013 12:00:00"]
    return legacy.parse_bytes(xlsx_bytes([head, *rows]), "MT_FICT.xls").set_index("label")


def test_legacy_adjacent_units_before_period_header_identify_physical_columns():
    # An XLS-like rectangular grid: no previous data block, no column shift and no default.
    f = _legacy([["Bilanço"], ["Raporlama Birimi", "Bin TL", "USD"],
                 [None, "Cari Dönem", "Önceki Dönem"], ["TOPLAM VARLIKLAR", 2, 9]])
    assert f.loc["TOPLAM VARLIKLAR", "current"] == 2_000
    assert pd.isna(f.loc["TOPLAM VARLIKLAR", "previous"])


def test_legacy_shifted_period_columns_and_new_section_need_fresh_evidence():
    f = _legacy([["Bilanço"], [None, "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "Bin TL", "USD"],
                 ["TOPLAM VARLIKLAR", 2, 9], [None, "Önceki Dönem", "Cari Dönem"], ["Nakit ve Benzerleri", 3, 5],
                 ["Raporlama Birimi", "USD", "TL"], ["Dönen Varlıklar", 1, 7], ["Gelir Tablosu"],
                 [None, "Önceki Dönem", "Cari Dönem"], ["Satış Gelirleri", 4, 8]])
    assert f.loc["TOPLAM VARLIKLAR", "current"] == 2_000
    assert pd.isna(f.loc["TOPLAM VARLIKLAR", "previous"])
    assert f.loc["Nakit ve Benzerleri", ["current", "previous"]].isna().all()
    assert f.loc["Dönen Varlıklar", "current"] == 7
    assert pd.isna(f.loc["Dönen Varlıklar", "previous"])
    assert f.loc["Satış Gelirleri", ["current", "previous"]].isna().all()


def filing(year, q, nid, revenue, release, **changes):
    end = pd.Period(f"{year}Q{q}", freq="Q-DEC").end_time.strftime("%Y-%m-%d")
    return {**dict.fromkeys(items.ITEMS, np.nan), "code": "FICT", "year": year, "quarter": q,
            "source": "kap_legacy", "source_file": f"mock-{nid}", "notification_id": nid,
            "published": pd.Timestamp(release).strftime("%d.%m.%Y %H:%M:%S"), "statement_type": "Konsolide",
            "total_assets": 900., "ytd_revenue": revenue, "unit_to_tl": 1.,
            "period_start": f"{year}-01-01", "period_end": end, "measurement_basis": "TRY:nominal",
            "comparison_scope": "FICT:perimeter-A", "comparison_ref": f"fiction-{nid}#note1", **changes}


def test_snapshot_cannot_retime_a_known_future_revision_before_cutoff():
    a = filing(2023, 1, 11, 72., "2023-04-25T13:00:00")
    b = filing(2023, 1, 12, 900., "2023-04-25T17:00:00")
    # The external map disagrees with the revision's own explicitly timestamped row.
    times = {11: "2023-04-25T13:00:00", 12: "2023-04-25T15:00:00"}
    try:
        f = panel.quarterly_panel_as_of(pd.DataFrame([b, a]), times, "2023-04-25T16:00:00")
    except ValueError:
        return
    assert f.empty or pd.isna(f.q_revenue.item()) or f.q_revenue.item() == 72.


def test_uppercase_turkish_consolidated_label_is_not_an_unknown_scope():
    ts = "2023-04-25T13:00:00"
    a = filing(2023, 1, 11, 72., ts, statement_type="KONSOLİDE")
    f = panel.quarterly_panel_as_of(pd.DataFrame([a]), {11: ts}, ts)
    assert f.q_revenue.item() == 72.


def test_revision_cutoff_inclusive_no_old_cell_filling_and_no_solo_mix():
    times = {11: "2023-04-25T13:00:00", 12: "2023-04-25T13:00:01"}
    a = filing(2023, 1, 11, 72., times[11], cash=15.)
    b = filing(2023, 1, 12, 83., times[12])
    before, boundary = (panel.quarterly_panel_as_of(pd.DataFrame([b, a]), times, x) for x in
                        ("2023-04-25T10:00:00.999999+00:00", "2023-04-25T10:00:01+00:00"))
    assert before.q_revenue.item() == 72 and before.cash.item() == 15
    assert boundary.q_revenue.item() == 83 and pd.isna(boundary.cash.item())
    with pytest.raises(ValueError):
        panel.quarterly_panel(pd.DataFrame([a, {**b, "statement_type": "Solo"}]))
    with pytest.raises(ValueError):
        panel.quarterly_panel(pd.DataFrame([a, {**b, "published": a["published"]}]))


def test_2023_restatement_needs_same_basis_and_must_be_public_by_h1():
    q1 = filing(2023, 1, 11, 70., "2023-04-25T12:00:00", measurement_basis="TRY:2023-03-31")
    h1 = filing(2023, 2, 12, 255., "2023-07-20T18:00:00", measurement_basis="TRY:2023-06-30")
    rev = filing(2023, 1, 13, 95., "2023-07-20T17:59:59", measurement_basis="TRY:2023-06-30")
    late = {**rev, "published": "20.07.2023 18:00:01"}
    assert pd.isna(panel.quarterly_panel(pd.DataFrame([q1, h1])).q_revenue.iloc[-1])
    assert pd.isna(panel.quarterly_panel(pd.DataFrame([q1, h1, late])).q_revenue.iloc[-1])
    assert panel.quarterly_panel(pd.DataFrame([q1, h1, rev])).q_revenue.iloc[-1] == 160.


def test_ttm_across_2023_transition_requires_three_truly_comparable_periods():
    basis = "TRY:2023-12-31"
    old = filing(2023, 1, 11, 82., "2024-01-12T12:00:00", measurement_basis=basis)
    fy = filing(2023, 4, 12, 513., "2024-02-15T12:00:00", measurement_basis=basis)
    now = filing(2024, 1, 13, 116., "2024-04-25T12:00:00", measurement_basis=basis)
    assert panel.quarterly_panel(pd.DataFrame([old, fy, now])).ttm_revenue.iloc[-1] == 547.
    nominal = {**old, "measurement_basis": "TRY:nominal"}
    assert pd.isna(panel.quarterly_panel(pd.DataFrame([nominal, fy, now])).ttm_revenue.iloc[-1])


def test_memberless_zip_does_not_block_next_valid_bulletin(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w"):
        pass
    good = zip_bytes("synthetic.csv", CSV_BULLETIN.encode())
    def once(body):
        return bulletin.download("2023-04-25", "2023-04-25", tmp_path, 0, 0, fetch=lambda _: body)
    initial = once(buf.getvalue())
    later = once(good)
    assert (initial["downloaded"], later["downloaded"]) == (0, 1)
    rows, bad = bulletin.parse_dir(tmp_path)
    assert not bad and not rows.empty


@pytest.mark.parametrize(("statuses", "cached"), [((404, 404), True), ((404, 503), False)])
def test_missing_day_requires_two_http_confirmations(tmp_path, statuses, cached):
    replies = iter(statuses)
    def fetch(_):
        raise HTTPError("https://synthetic.invalid/", next(replies), "synthetic", {}, None)
    result = bulletin.download("2023-04-25", "2023-04-25", tmp_path, 0, 0, fetch=fetch)
    path = tmp_path / "missing.txt"
    assert result["missing"] == int(cached) and result["failed"] == int(not cached)
    assert (path.read_text().splitlines() if path.exists() else []) == (["20230425"] if cached else [])


def test_cli_mixed_batch_preserves_prior_csv_and_removes_staging(tmp_path):
    (tmp_path / "thb202304251.zip").write_bytes(zip_bytes("fiction.csv", CSV_BULLETIN.encode()))
    (tmp_path / "thb202304261.zip").write_bytes(b"incomplete fixture")
    out = tmp_path / "previous.csv"
    out.write_bytes(b"previous complete table")
    before = set(tmp_path.iterdir())
    assert cli.main(["bulletin-parse", str(tmp_path), "-o", str(out)]) != 0
    assert out.read_bytes() == b"previous complete table" and set(tmp_path.iterdir()) == before


def test_unambiguous_fy_and_current_assets_survive_end_to_end():
    bal = ("", "Kalem", "Dipnot", "Cari Dönem 31.12.2023", "Önceki Dönem 31.12.2022")
    inc = ("", "Kalem", "Dipnot", "Cari Dönem 01.01.2023 - 31.12.2023", "Önceki Dönem 01.01.2022 - 31.12.2022")
    t = table((UNIT, "TL"), BAL, bal, ("", "TOPLAM VARLIKLAR", "", "160", "10"), INC, inc, ("", "Hasılat", "", "491", "83"))
    f = panel.quarterly_panel(items.from_html(parse(t, quarter=4)))
    assert (f.total_assets.item(), f.ttm_revenue.item()) == (160, 491)


def test_cli_writer_error_after_partial_bytes_never_replaces_old_file(tmp_path, monkeypatch):
    (tmp_path / "thb202304251.zip").write_bytes(zip_bytes("fiction.csv", CSV_BULLETIN.encode()))
    out = tmp_path / "prices.csv"
    out.write_bytes(b"stable table")
    before = set(tmp_path.iterdir())

    def interrupted_write(self, staged, **kwargs):
        staged.write_bytes(b"unpublished fragment")
        assert out.read_bytes() == b"stable table"
        raise OSError("simulated write interrupted")

    monkeypatch.setattr(pd.DataFrame, "to_csv", interrupted_write)
    assert cli.main(["bulletin-parse", str(tmp_path), "-o", str(out)]) != 0
    assert out.read_bytes() == b"stable table" and set(tmp_path.iterdir()) == before
