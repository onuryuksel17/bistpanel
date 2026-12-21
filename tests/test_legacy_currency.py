"""One scale belongs to one explicit reporting currency and period column."""
import numpy as np
import pandas as pd
import pytest

from bistpanel.kap import items, legacy

from .conftest import legacy_rows, xlsx_bytes


@pytest.mark.parametrize(("unit", "expected"), [
    ("TL", 1), ("BİN TL", 1_000), ("MİLYON TL", 1_000_000),
    ("Bin Türk Lirası", 1_000), (" TRY ", 1), ("1.000 TL", 1_000),
    ("1.000.000 TL", 1_000_000), ("USD", None), ("BİN USD", None),
    ("MİLYON USD", None), ("EUR", None), ("MİLYON EUR", None),
    ("", None), ("   ", None), ("unknown", None), ("TL / USD", None),
    ("BİN", None), ("MİLYON ?", None), ("BİLİNMEYEN TL", None),
])
def test_explicit_legacy_tl_unit_only(unit, expected):
    value = legacy._unit_multiplier(unit)
    if expected is None:
        assert np.isnan(value)
    else:
        assert value == expected


@pytest.mark.parametrize(("cur_unit", "prev_unit", "cur", "prev"), [
    ("BİN TL", "USD", 2_000, None),
    ("MİLYON USD", "MİLYON TL", None, 3_000_000),
    ("", "TL", None, 3),
    ("TL", "", 2, None),
    ("BİN TL", "MİLYON TL", 2_000, 3_000_000),
    ("BİN USD", "BİN USD", None, None),
])
def test_period_columns_do_not_borrow_currency_or_scale(cur_unit, prev_unit, cur, prev):
    rows = legacy_rows()[:3] + [["Raporlama Birimi", cur_unit, prev_unit], ["TOPLAM VARLIKLAR", 2, 3]]
    long = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    assert list(long.columns) == legacy.COLUMNS
    values = long.loc[long.label == "TOPLAM VARLIKLAR"].iloc[0]
    assert pd.isna(values.current) if cur is None else values.current == cur
    assert pd.isna(values.previous) if prev is None else values.previous == prev
    mapped = items.from_legacy(long)
    current = mapped.loc[mapped.year == 2009, "total_assets"].iloc[0]
    previous = mapped.loc[(mapped.year == 2008) & (mapped.quarter == 4), "total_assets"].iloc[0]
    assert pd.isna(current) if cur is None else current == cur
    assert pd.isna(previous) if prev is None else previous == prev


def test_statement_without_any_unit_evidence_does_not_assume_tl():
    rows = legacy_rows()[:3] + [["TOPLAM VARLIKLAR", 2, 3]]
    long = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    assert long.loc[long.label == "TOPLAM VARLIKLAR", ["current", "previous"]].isna().all().all()

@pytest.mark.parametrize(("unit", "expected"), [("(Bin TL)", 1_000), ("(Milyon Türk Lirası)", 1_000_000),
                                               ("(TL / USD)", None), ("(BİN TL", None)])
def test_optional_paired_parentheses_do_not_weaken_currency_check(unit, expected):
    value = legacy._unit_multiplier(unit)
    assert np.isnan(value) if expected is None else value == expected


@pytest.mark.parametrize(("heading", "section", "label"), [
    ("Gelir Tablosu", "income", "Satış Gelirleri"),
    ("Bilanço", "balance", "DÖNEN VARLIKLAR"),  # even a repeated block starts without units
])
def test_new_section_requires_its_own_reporting_units(heading, section, label):
    periods = [None, "Cari Dönem", "Önceki Dönem"]
    rows = legacy_rows(code="SYNTH")[:3] + [
        ["Raporlama Birimi", "Bin TL", "Milyon TL"],
        ["TOPLAM VARLIKLAR", 2, 3],
        [heading],
        periods,
        [label, 5, 7],  # no reporting-unit row anywhere in this block
        ["Nakit Akış Tablosu"],
        periods,
        ["Raporlama Birimi", "Milyon TL", "TL"],
        ["Ödenen Temettüler", -11, -13],
    ]
    long = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")
    amounts = long.set_index(["section", "label"])[["current", "previous"]]
    assert amounts.loc[("balance", "TOPLAM VARLIKLAR")].tolist() == [2_000, 3_000_000]
    assert amounts.loc[("cashflow", "Ödenen Temettüler")].tolist() == [-11_000_000, -13]
    assert amounts.loc[(section, label)].isna().tolist() == [True, True]


@pytest.mark.parametrize(("cur_col", "prev_col", "cur_known", "prev_known"), [
    (1, 2, True, True),    # an identical header does not discard valid declarations
    (3, 4, False, False),  # both values move to previously undeclared columns
    (2, 1, False, False),  # both physical cells were declared for the other period
    (1, 3, True, False),   # the unchanged current column keeps its own evidence
    (3, 2, False, True),   # the unchanged previous column keeps its own evidence
])
def test_repeated_period_headers_keep_only_same_column_evidence(cur_col, prev_col, cur_known, prev_known):
    def at_columns(label, current, previous):
        row = [label, None, None, None, None]
        row[cur_col], row[prev_col] = current, previous
        return row

    rows = legacy_rows(code="SYNTH")[:3] + [
        ["Raporlama Birimi", "Bin TL", "Milyon TL"], ["TOPLAM VARLIKLAR", 2, 3],
        at_columns(None, "Cari Dönem", "Önceki Dönem"),
        at_columns("DÖNEN VARLIKLAR", 5, 7), at_columns("SIFIR SATIRI", 0, 0),
        at_columns("Raporlama Birimi", "TL", "Bin TL"), at_columns("YENİ BEYAN", 11, 13),
    ]
    out = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls").set_index("label")
    assert out.loc["TOPLAM VARLIKLAR", ["current", "previous"]].tolist() == [2_000, 3_000_000]
    cur, prev = out.loc["DÖNEN VARLIKLAR", ["current", "previous"]]
    assert cur == 5_000 if cur_known else pd.isna(cur)
    assert prev == 7_000_000 if prev_known else pd.isna(prev)
    zcur, zprev = out.loc["SIFIR SATIRI", ["current", "previous"]]
    assert zcur == 0 if cur_known else pd.isna(zcur)
    assert zprev == 0 if prev_known else pd.isna(zprev)
    assert out.loc["YENİ BEYAN", ["current", "previous"]].tolist() == [11, 13_000]


def test_previous_period_reappearing_after_absence_needs_new_declaration():
    rows = legacy_rows(code="SYNTH")[:3] + [
        ["Raporlama Birimi", "Bin TL", "Milyon TL"], ["TOPLAM VARLIKLAR", 2, 3],
        [None, "Cari Dönem"], ["CARİ TEK", 5, 7],
        [None, "Cari Dönem", "Önceki Dönem"], ["TEKRAR İKİ DÖNEM", 11, 13],
        ["Raporlama Birimi", "Bin TL", "TL"], ["YENİ BEYAN", 17, 19],
    ]
    out = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls").set_index("label")
    assert out.loc["CARİ TEK", "current"] == 5_000
    assert pd.isna(out.loc["CARİ TEK", "previous"])
    assert out.loc["TEKRAR İKİ DÖNEM", "current"] == 11_000
    assert pd.isna(out.loc["TEKRAR İKİ DÖNEM", "previous"])
    assert out.loc["YENİ BEYAN", ["current", "previous"]].tolist() == [17_000, 19]


@pytest.mark.parametrize(("head", "units", "values"), [
    ([None, "Cari Dönem", "Cari Dönem", "Önceki Dönem"], ["TL", "Bin TL", "TL"], [2, 9, 1]),
    ([None, "Cari Dönem", "Önceki Dönem", "Önceki Dönem"], ["TL", "Bin TL", "TL"], [2, 9, 1]),
    ([None, "Önceki Dönem", "Önceki Dönem"], ["Bin TL", "TL"], [9, 1]),
])
def test_duplicate_logical_period_in_one_header_is_not_arbitrarily_selected(head, units, values):
    rows = legacy_rows(code="SYNTH")[:2] + [head, ["Raporlama Birimi", *units], ["TOPLAM VARLIKLAR", *values]]
    with pytest.raises(ValueError, match="ambiguous legacy period header"):
        legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")


def test_previous_only_header_does_not_leave_old_current_column_active():
    rows = legacy_rows(code="SYNTH")[:3] + [
        ["Raporlama Birimi", "Bin TL", "Milyon TL"], ["TOPLAM VARLIKLAR", 2, 3],
        [None, None, "Önceki Dönem"], ["DÖNEN VARLIKLAR", 5, 7],
    ]
    with pytest.raises(ValueError, match="legacy period header without current"):
        legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls")


def _a6_legacy(rows):
    head = ["KURGU / FICT , 2013/3 Aylık [Konsolide] 30.04.2013 12:00:00"]
    return legacy.parse_bytes(xlsx_bytes([head, *rows]), "MT_FICT.xls").set_index("label")


def test_legacy_adjacent_units_before_period_header_identify_physical_columns():
    # An XLS-like rectangular grid: no previous data block, no column shift and no default.
    f = _a6_legacy([["Bilanço"], ["Raporlama Birimi", "Bin TL", "USD"],
                 [None, "Cari Dönem", "Önceki Dönem"], ["TOPLAM VARLIKLAR", 2, 9]])
    assert f.loc["TOPLAM VARLIKLAR", "current"] == 2_000
    assert pd.isna(f.loc["TOPLAM VARLIKLAR", "previous"])


@pytest.mark.parametrize("between", [[None], ["Raporlama Birimi", "Milyon TL", "TL"], ["unrelated", 11, 13]])
def test_legacy_unit_preamble_cannot_jump_a_row_or_choose_one_of_competing_scales(between):
    f = _a6_legacy([["Bilanço"], ["Raporlama Birimi", "Bin TL", "TL"], between,
                    [None, "Cari Dönem", "Önceki Dönem"], ["TOPLAM VARLIKLAR", 2, 9]])
    assert f.loc["TOPLAM VARLIKLAR", ["current", "previous", "verified_current_tl", "verified_previous_tl"]].isna().all()


def test_legacy_preamble_uses_named_physical_cells_not_first_currency_or_previous_section():
    f = _a6_legacy([["Bilanço"], ["RAPORLAMA BİRİMİ", "USD", "Bin TL"],
                    [None, "ÖNCEKİ DÖNEM", "CARİ DÖNEM"], ["TOPLAM VARLIKLAR", 2, 9],
                    ["Gelir Tablosu"], [None, "Önceki Dönem", "Cari Dönem"], ["Hasılat", 12, 15]])
    assert f.loc["TOPLAM VARLIKLAR", "current"] == f.loc["TOPLAM VARLIKLAR", "verified_current_tl"] == 9000
    assert pd.isna(f.loc["TOPLAM VARLIKLAR", "previous"]) and pd.isna(f.loc["Hasılat", "current"])


@pytest.mark.parametrize("span,annual", [("01.07.2013 - 31.12.2013", False), ("01.01.2013 - 31.12.2013", True)])
def test_legacy_annual_heading_cannot_overrule_an_explicit_h2_for_current_or_previous(span, annual):
    from bistpanel import panel

    profit = "Esas Faaliyet Karı (Zararı)"
    rows = [["KURGU / FICT , 2013/Yıllık [Konsolide] 30.01.2014 12:00:00"],
            ["Bilanço"], ["", "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "TL", "TL"], ["TOPLAM VARLIKLAR", 160, 150],
            ["Gelir Tablosu"], ["", "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "TL", "TL"],
            ["Dönem", span, "01.01.2012 - 31.12.2012"], [profit, 41, 38], ["Hasılat", 491, 302]]
    d = legacy.parse_bytes(xlsx_bytes(rows), "MT_FICT.xls")
    p = d.loc[d.label.eq(profit)].iloc[0]
    assert p.previous == p.verified_previous_tl == 38
    assert p.current_tl_status == ("ok" if annual else "unverified_period")
    assert p.current == 41 if annual else pd.isna(p.current)
    out = panel.quarterly_panel(items.from_legacy(d)).iloc[0]
    assert out.ttm_revenue == 491 if annual else pd.isna(out.ttm_revenue)

@pytest.mark.parametrize("unit", ["Bin TL", "BinTL", "BİN TL", "Bin T.L.", "TL (Bin)", "1.000 TL"])
def test_listed_thousand_tl_spellings_convert_only_their_physical_column(unit):
    rows = legacy_rows()[:3] + [["Raporlama Birimi", unit, "USD"], ["TOPLAM VARLIKLAR", 7, 6]]
    raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_SYNTH.xls").iloc[0]
    assert legacy._unit_multiplier(unit) == 1000 and raw.current == raw.verified_current_tl == 7000
    assert raw.current_tl_status == "ok" and pd.isna(raw.previous) and raw.previous_tl_status == "unverified_unit"


@pytest.mark.parametrize("unit", ["BINTL", "bintl", "BınTL", "BinTRY", "BinTL/USD", "BinT.L.", "(BinTL)",
                                  "TL(Bin)", "TL (BIN)", "TL (Bin) USD", "Bin T L", "1.00 TL", "BinTL extra"])
def test_new_thousand_aliases_never_match_unlisted_lookalikes(unit):
    assert np.isnan(legacy._unit_multiplier(unit))
