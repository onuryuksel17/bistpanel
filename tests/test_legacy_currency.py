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
