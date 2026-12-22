"""Combined A0/A1 contracts. All issuers, source files, operands and outcomes are fictitious."""
import numpy as np
import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import html, items, legacy

from .conftest import xlsx_bytes
from .test_041_html_units import document, row, table, unit
from .test_panel_filing_basis import row as filing

P = "Esas Faaliyet Karı (Zararı)"
C = "İşletme Faaliyetlerinden Nakit Akışları"
F = "FICT_601_2024_2.xls"
I, CF = ("", "Kar veya Zarar Tablosu"), ("", "Nakit Akış Tablosu")
HEAD = ["", "Cari Dönem", "Önceki Dönem"]
BOOK = ["ÖRNEK / SYNTH , 2009/3 Aylık [Konsolide] 30.04.2009 18:00:00"]


def test_physical_unit_proves_the_four_a0_amounts_and_a1_ytd_not_quarter():
    header = ("", "Kalem", "Dipnot", "Cari Dönem", "Önceki Dönem", "Cari Dönem 01.04.2024 - 30.06.2024", "Önceki Dönem")
    d = html.parse_bytes(document(table(I, unit("1.000 TL"), header, ("", P, "", "(2)", "3", "0", "(4)")),
                                  table(CF, unit("USD"), ("", C, "", "7", "6", "11", "12"))), F)
    profit, cfo = d.iloc[0], d.iloc[1]
    assert profit[["current", "previous", "current_3m", "previous_3m", "unit"]].tolist() == [-2000, 3000, 0, -4000, 1000]
    assert profit[["verified_current_tl", "verified_previous_tl", "current_3m_start", "current_3m_end"]].tolist() == [-2000, 3000, "2024-04-01", "2024-06-30"]
    assert cfo[["current", "verified_current_tl", "unit"]].isna().all() and cfo.current_tl_status == "unverified_unit"
    with pytest.warns(UserWarning, match="ytd_cfo"):
        f = items.from_html(d).iloc[0]
    assert f.ytd_operating_profit == -2000 and pd.isna(f.ytd_cfo)


def test_html_merged_geometry_and_mixed_scopes_never_certify_a1():
    merged = row(("", P, "", "0", "4")).replace("<td></td>", "<td colspan='2'></td>", 1)
    d = html.parse_bytes(document("<table>" + row(I) + row(unit("TL")) + merged + "</table>"), F)
    assert d.loc[0, ["current", "verified_current_tl", "unit"]].isna().all() and d.loc[0, "current_tl_status"] == "unverified_unit"
    with pytest.warns(UserWarning, match="conflicting statement types"):
        d = html.parse_bytes(document(table(("Finansal Tablo Niteliği", "Solo"), I, unit("TL"), ("", P, "", "0", "4")),
                                      table(("Finansal Tablo Niteliği", "Konsolide"), CF, unit("Bin TL"), ("", C, "", "5", "6"))), F)
    assert d[["current", "previous", "verified_current_tl", "verified_previous_tl", "unit"]].isna().all().all()
    assert set(d.current_tl_status) == {"unverified_unit"}
    with pytest.warns(UserWarning, match="unverified unit"):
        assert items.from_html(d)[["ytd_operating_profit", "ytd_cfo"]].isna().all().all()


def test_legacy_relocation_preserves_only_the_static_column_and_section_reset_still_applies():
    rows = [BOOK, ["Gelir Tablosu"], HEAD, ["Raporlama Birimi", "(Bin TL)", "TL"], [P, -3, 4],
            ["Nakit Akış Tablosu"], HEAD, ["fresh section without declaration", 5, 6], ["Raporlama Birimi", "TL", "Bin TL"],
            ["", "dipnot", "Önceki Dönem", "Cari Dönem"], [C, 99, 7, 0]]
    d = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls").set_index("label", drop=False)
    assert d.loc["fresh section without declaration", ["current", "previous", "verified_current_tl", "verified_previous_tl"]].isna().all()
    assert d.loc[P, ["current", "verified_current_tl", "previous", "verified_previous_tl"]].tolist() == [-3000, -3000, 4, 4]
    assert d.loc[C, ["current", "verified_current_tl"]].isna().all() and d.loc[C, ["previous", "verified_previous_tl"]].tolist() == [7000, 7000]
    with pytest.warns(UserWarning, match="ytd_cfo"):
        out = items.from_legacy(d.reset_index(drop=True))
    assert out.ytd_operating_profit.iloc[0] == -3000 and pd.isna(out.ytd_cfo.iloc[0]) and out.ytd_cfo.iloc[2] == 7000


@pytest.mark.parametrize("order", [("TL", "USD"), ("USD", "TL")])
def test_legacy_unproved_duplicate_zero_cannot_disappear_during_dedup(order):
    rows = [BOOK]
    for scope_unit in order:
        rows += [["Gelir Tablosu"], HEAD, ["Raporlama Birimi", scope_unit, "TL"], [P, 0, 7]]
    with pytest.warns(UserWarning, match="unverified unit"):
        out = items.from_legacy(legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls"))
    assert pd.isna(out.iloc[0].ytd_operating_profit) and out.iloc[2].ytd_operating_profit == 7


def test_items_does_not_weaken_identity_or_reinterpret_nominal_capital():
    parsed = html.parse_bytes(document(table(("", "Finansal Durum Tablosu"), unit("Bin TL"), ("", "Ödenmiş Sermaye", "", "7", "6"),
                                             I, unit("TL"), ("", P, "", "0", "(3)"))), F)
    f = items.from_html(parsed).iloc[0]
    assert f.paid_in_capital == 7000 and f.ytd_operating_profit == 0
    assert "nominal TL, not a legal share count" in items.ITEMS["paid_in_capital"]
    with pytest.raises(ValueError, match="repeated source row"):
        items.from_html(pd.concat([parsed, parsed.tail(1)], ignore_index=True))
    bad = parsed.copy()
    bad["verified_current_tl"] = bad.verified_current_tl.astype(object)
    bad.loc[bad.label.eq(P), "verified_current_tl"] = True
    with pytest.warns(UserWarning, match="inconsistent ok status"):
        assert pd.isna(items.from_html(bad).iloc[0].ytd_operating_profit)


def test_old_schema_and_a1_rows_share_the_same_whole_filing_and_tms29_gates():
    old = filing(2024, 1, 100., 1, ytd_cfo=90., ytd_operating_profit=70., measurement_basis="TRY:2024-03-31",
                 published="28.04.2024 10:00:00")
    new = filing(2024, 1, 120., 3, ytd_cfo=np.nan, ytd_operating_profit=80., measurement_basis="TRY:2024-03-31",
                 published="29.04.2024 10:00:00")
    half = filing(2024, 2, 260., 4, ytd_cfo=130., ytd_operating_profit=115., measurement_basis="TRY:2024-06-30")
    d = pd.DataFrame([old, half, new])
    q1 = panel._whole_filings(d).iloc[0]
    assert q1.notification_id == 3 and pd.isna(q1.ytd_cfo) and q1.ytd_operating_profit == 80
    old_schema = d.drop(columns=["ytd_cfo", "ytd_operating_profit"])
    p = panel.quarterly_panel(d)
    assert pd.isna(p.q_revenue.iloc[1])
    # A17 exposes these six flows. Their absence in an old export is unknown,
    # not zero, and it cannot affect any of the established output columns.
    added = [f"{term}_{metric}" for metric in ("cfo", "operating_profit") for term in ("ytd", "q", "ttm")]
    old_panel = panel.quarterly_panel(old_schema)
    pd.testing.assert_frame_equal(p.drop(columns=added), old_panel.drop(columns=added))
    assert old_panel[added].isna().all().all()
    assert p.ytd_operating_profit.tolist() == [80., 115.] and p.q_operating_profit.iloc[0] == 80.
    assert pd.isna(p.ytd_cfo.iloc[0]) and p.ytd_cfo.iloc[1] == 130.
    assert pd.isna(p.q_operating_profit.iloc[1]) and p[["q_cfo", "ttm_cfo", "ttm_operating_profit"]].isna().all().all()
    d.loc[d.notification_id.eq(3), "measurement_basis"] = "TRY:2024-06-30"
    d.loc[d.notification_id.eq(3), "published"] = "01.07.2024 10:00:00"  # restatement cannot predate its June basis
    restated = panel.quarterly_panel(d)
    assert (restated.q_revenue.iloc[1], restated.q_operating_profit.iloc[1]) == (140., 35.)
    assert pd.isna(restated.q_cfo.iloc[1])  # restating the basis does not backfill the missing parent filing value

@pytest.mark.parametrize("title,label,item", [(I, P, "ytd_operating_profit"), (CF, C, "ytd_cfo")])
@pytest.mark.parametrize("metadata,raw,status", [
    (("SUNUM PARA BİRİMİ", "USD"), ("7", "6"), "unverified_unit"),
    (("", "Kalem", "Dipnot", "Önceki Dönem 31.12.2022", "Cari Dönem 31.03.2023"), ("10", "160"), "unverified_period"),
])
def test_a1_cannot_certify_a0_amount_with_ignored_currency_or_reversed_period_units(title, label, item, metadata, raw, status):
    # A0 inherited risks: don't bless an ignored USD declaration or the wrong period as A1 verified TL.
    d = html.parse_bytes(document(table(unit("Bin TL"), ("", "Finansal Durum Tablosu"), ("", "TOPLAM VARLIKLAR", "", "10", "8"),
                                        title, unit("Bin TL"), metadata, ("", label, "", *raw)),
                                  table(I, unit("TL"), ("", "Hasılat", "", "5", "3"))), F)
    line = d.loc[d.label.eq(label)].iloc[0]
    assert line.current_tl_status == line.previous_tl_status == status
    assert pd.isna(line.verified_current_tl) and pd.isna(line.verified_previous_tl)
    with pytest.warns(UserWarning, match=item):
        out = items.from_html(d).iloc[0]
    assert pd.isna(out[item]) and out.ytd_revenue == 5


@pytest.mark.parametrize("header,raw,status", [
    (["RAPORLAMA BİRİMİ", "USD", "USD"], [P, 7, 6], "unverified_unit"),
    (["", "ÖNCEKİ DÖNEM", "CARİ DÖNEM"], [P, 10, 160], "unverified_unit"),  # roles now parsed; moved columns need fresh units
])
def test_legacy_does_not_mark_ignored_unit_or_period_header_as_verified(header, raw, status):
    d = legacy.parse_bytes(xlsx_bytes([BOOK, ["Gelir Tablosu"], HEAD, ["Raporlama Birimi", "Bin TL", "TL"],
                                      header, raw]), "MT_SYNTH.xls")
    line = d.loc[d.label.eq(P)].iloc[0]
    assert line.current_tl_status == line.previous_tl_status == status
    assert pd.isna(line.verified_current_tl) and pd.isna(line.verified_previous_tl)
    with pytest.warns(UserWarning, match="ytd_operating_profit"):
        assert items.from_legacy(d).ytd_operating_profit.isna().all()


@pytest.mark.parametrize("title,label,item", [(I, P, "ytd_operating_profit"), (CF, C, "ytd_cfo")])
@pytest.mark.parametrize("cur,prev,cur_ok,prev_ok", [
    ("01.07.2023 - 31.12.2023", "01.07.2022 - 31.12.2022", False, False),
    ("01.01.2023 - 31.12.2023", "01.07.2022 - 31.12.2022", True, False),
    ("01.01.2023 - 30.09.2023", "01.01.2022 - 31.12.2022", False, True),
    ("01.01.2023 - 31.12.2023", "01.01.2022 - 31.12.2022", True, True),
])
def test_explicit_flow_period_must_agree_with_ytd_not_only_filename(title, label, item, cur, prev, cur_ok, prev_ok):
    hdr = ("", "Kalem", "Dipnot", "Cari Dönem " + cur, "Önceki Dönem " + prev)
    d = html.parse_bytes(document(table(unit("Bin TL"), title, hdr, ("", label, "", "(150)", "120"))), "FICT_612_2023_4.xls")
    line = d.iloc[0]
    for end, ok, expected in [("current", cur_ok, -150_000), ("previous", prev_ok, 120_000)]:
        assert line[f"{end}_tl_status"] == ("ok" if ok else "unverified_period")
        assert line[f"verified_{end}_tl"] == expected if ok else pd.isna(line[f"verified_{end}_tl"])
    if cur_ok:
        assert items.from_html(d).iloc[0][item] == -150_000
    else:
        with pytest.warns(UserWarning, match=item):
            assert pd.isna(items.from_html(d).iloc[0][item])
