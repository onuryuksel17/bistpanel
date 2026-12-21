"""Independent, wholly synthetic audit of PR #47 on its exact reviewed tree."""
from html import escape

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import html, items, legacy

from .conftest import xlsx_bytes

OP = "Esas Faaliyet Kârı (Zararı)"
CF = "İşletme Faaliyetlerinden Nakit Akışları"
I = "Kar veya Zarar Tablosu"
C = "Nakit Akış Tablosu"
UNIT = "Sunum Para Birimi"
SCOPE = "Finansal Tablo Niteliği"
PREVIOUS = "Önceki Dönem"
CURRENT = "Cari Dönem"


def row(*cells):
    return "<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in cells) + "</tr>"


def table(*rows):
    return "<table>" + "".join(rows) + "</table>"


def scan(*tables, quarter=4):
    source = ("<html><body>" + "".join(tables) + "</body></html>").encode()
    return html.parse_bytes(source, f"FICT_961_2022_{quarter}.xls")


def amt(label, current, previous):
    return row("", label, "", current, previous)


def xls(*rows):
    book = [["KURGU / FICT , 2013/Yıllık [Konsolide] 15.02.2014 18:00:00"], *rows]
    return legacy.parse_bytes(xlsx_bytes(book), "MT_FICT.xls")


@pytest.mark.parametrize(("heading", "label", "key"), [(I, OP, "ytd_operating_profit"), (C, CF, "ytd_cfo")])
def test_shifted_explicit_usd_label_cannot_verify_tl(heading, label, key):
    # An ordinary empty layout cell precedes the label. The local USD evidence is unambiguous.
    t = table(row(UNIT, "Bin TL"), row("", heading), row("", UNIT, "USD"), amt(label, 7, 5))
    try:
        lines = scan(t)
        out = items.from_html(lines)
    except ValueError:
        return
    assert pd.isna(out.iloc[0][key]), lines[["label", "verified_current_tl", "current_tl_status"]]


@pytest.mark.parametrize(("heading", "label", "key"), [(I, OP, "ytd_operating_profit"), (C, CF, "ytd_cfo")])
def test_a_visible_spanning_period_header_cannot_switch_the_year(heading, label, key):
    # Five physical columns: [Kalem across two] [Dipnot] [prior] [current].
    hdr = "<tr><th colspan='2'>Kalem</th><th>Dipnot</th><th>Önceki Dönem</th><th>Cari Dönem</th></tr>"
    t = table(row("", heading), row(UNIT, "TL"), hdr, amt(label, 12, 86))
    try:
        out = items.from_html(scan(t))
    except ValueError:
        return
    value = out.iloc[0][key]
    assert pd.isna(value) or value == 86, f"previous year's 12 must not become the current year's {key}"


@pytest.mark.parametrize(("heading", "label", "key"), [("Gelir Tablosu", OP, "ytd_operating_profit"), (C, CF, "ytd_cfo")])
def test_legacy_explicit_subannual_period_is_not_a_verified_fy(heading, label, key):
    # No YTD prior to July. File says Yıllık, but the current physical column says July–December.
    d = xls([heading], ["", CURRENT, PREVIOUS], ["Raporlama Birimi", "TL", "TL"],
            ["Dönem", "01.07.2013 - 31.12.2013", "01.01.2012 - 31.12.2012"], [label, 41, 37])
    out = items.from_legacy(d)
    assert pd.isna(out.iloc[0][key]), d.loc[d.label.eq(label), ["verified_current_tl", "current_tl_status"]]


def test_different_table_scopes_cannot_be_combined_into_one_filing():
    left = table(row(SCOPE, "Konsolide"), row("", I), row(UNIT, "TL"), amt(OP, 81, 73))
    right = table(row("FİNANSAL TABLO NİTELİĞİ", "Solo"), row("", C), row(UNIT, "TL"), amt(CF, 42, 31))
    try:
        out = items.from_html(scan(left, right))
    except ValueError:
        return
    assert out.empty or not out[["ytd_operating_profit", "ytd_cfo"]].notna().all(axis=1).any()


def test_one_polarity_unqualified_operating_profit_is_usable():
    t = table(row("", I), row(UNIT, "Bin TL"), amt("Esas Faaliyet Kârı", 7, 6),
              amt("Finansman Gideri Öncesi Faaliyet Kârı", 19, 18))
    assert items.from_html(scan(t)).iloc[0].ytd_operating_profit == 7_000


@pytest.mark.parametrize(("method", "cf_label", "cf_signed"), [
    ("Doğrudan Yöntem", "İşletme Faaliyetlerinden Sağlanan Net Nakit", -4),
    ("Dolaylı Yöntem", "A) İşletme Faaliyetlerinden Nakit Akışları", 0),
])
def test_signed_totals_direct_or_indirect_ignore_child_rows_and_distractors(method, cf_label, cf_signed):
    inc = table(row("", I), row(UNIT, "Bin TL"), amt("FAALİYET KARI / ZARARI", "(17)", "3"),
                amt("- Esas Faaliyet Kârı (Zararı)", 415, 418))
    cash = table(row("", f"{C} ({method})"), row(UNIT, "TL"),
                 amt("Finansman Faaliyetlerinden Nakit Akışları", 999, 888),
                 amt(cf_label, "(4)" if cf_signed else "0", "2"), amt("- " + cf_label, "450", "360"))
    out = items.from_html(scan(inc, cash)).iloc[0]
    assert (out.ytd_operating_profit, out.ytd_cfo) == (-17_000, cf_signed)


@pytest.mark.parametrize(("source", "expected_op", "expected_cfo"), [
    ("separate", -2_000, 0),
    ("missing", -2_000, np.nan),
    ("foreign", -2_000, np.nan),
])
def test_html_table_boundaries_and_real_zero(source, expected_op, expected_cfo):
    left = table(row("", I), row(UNIT, "Bin TL"), amt(OP, "(2)", "5"))
    right = table(row("", C), row(UNIT, "TL") if source == "separate" else row(UNIT, "USD") if source == "foreign" else "", amt(CF, 0, 2))
    x = items.from_html(scan(left, right)).iloc[0]
    assert x.ytd_operating_profit == expected_op
    assert pd.isna(x.ytd_cfo) if pd.isna(expected_cfo) else x.ytd_cfo == expected_cfo


def test_legacy_currency_moved_period_and_section_reset_are_independent():
    d = xls(["Gelir Tablosu"], ["", CURRENT, PREVIOUS], ["Raporlama Birimi", "(Bin Türk Lirası)", "Bin USD"],
            [OP, -3, 6], ["", PREVIOUS, CURRENT], ["Yeni sütun", 2, 9], ["Raporlama Birimi", "USD", "TL"],
            ["Yeniden tanımlı", 7, 8], [C], ["", CURRENT, PREVIOUS], [CF, 0, 4])
    x = d.set_index("label")
    assert x.loc[OP, "verified_current_tl"] == -3_000 and pd.isna(x.loc[OP, "verified_previous_tl"])
    assert x.loc["Yeni sütun", ["verified_current_tl", "verified_previous_tl"]].isna().all()
    assert x.loc["Yeniden tanımlı", "verified_current_tl"] == 8 and pd.isna(x.loc["Yeniden tanımlı", "verified_previous_tl"])
    assert x.loc[CF, ["verified_current_tl", "verified_previous_tl"]].isna().all()


def test_known_veto_forms_reject_wrong_roles_currency_and_annual_duration():
    for hdr in (row("SUNUM PARA BİRİMİ", "USD"),
                row("", "Kalem", "Dipnot", PREVIOUS, CURRENT),
                row("", "Kalem", "Dipnot", CURRENT + " 01.07.2022 - 31.12.2022", PREVIOUS + " 01.01.2021 - 31.12.2021")):
        t = table(row("", I), row(UNIT, "TL"), hdr, amt(OP, 4, 2))
        assert pd.isna(items.from_html(scan(t)).iloc[0].ytd_operating_profit)
    hdr = row("", "Kalem", "Dipnot", CURRENT + " 01.01.2022 - 31.12.2022", PREVIOUS + " 01.01.2021 - 31.12.2021")
    assert items.from_html(scan(table(row("", I), row(UNIT, "TL"), hdr, amt(OP, 4, 2)))).iloc[0].ytd_operating_profit == 4


def test_revised_older_receipt_never_fills_balance_or_decides_incomparable_quarter():
    def filing(q, nid, rev, basis, pub, **extra):
        return {**dict.fromkeys(items.ITEMS, np.nan), "code": "FICT", "year": 2023, "quarter": q,
                "notification_id": nid, "source_file": f"fiction-{nid}", "source": "kap_html",
                "statement_type": "Solo", "period_start": "2023-01-01", "period_end": "2023-03-31" if q == 1 else "2023-06-30",
                "measurement_basis": basis, "published": pub, "comparison_scope": "FICT:perimeter-A",
                "comparison_ref": f"fiction-{nid}#note-1", "ytd_revenue": rev, "total_assets": 240., **extra}
    old = filing(1, 1, 81, "TRY:2023-03-31", "01.05.2023 12:00:00", cash=17., ytd_cfo=7.)
    rev = filing(1, 2, 91, "TRY:2023-03-31", "14.07.2023 12:00:00", ytd_operating_profit=-3.)
    half = filing(2, 3, 213, "TRY:2023-06-30", "15.07.2023 12:00:00")
    a = pd.DataFrame([half, old, rev])
    win = panel._whole_filings(a).iloc[0]
    assert win.notification_id == 2 and pd.isna(win.cash) and pd.isna(win.ytd_cfo) and win.ytd_operating_profit == -3
    bad = panel.quarterly_panel(a)
    assert pd.isna(bad.q_revenue.iloc[1])
    pd.testing.assert_frame_equal(bad, panel.quarterly_panel(a.drop(columns=["ytd_cfo", "ytd_operating_profit"])))
    a.loc[a.notification_id.eq(2), "measurement_basis"] = "TRY:2023-06-30"
    assert panel.quarterly_panel(a).q_revenue.iloc[1] == 122
