"""A22: what a whole annual workbook states about its period, seen from its literal cells."""
import warnings

import pandas as pd
import pytest

from bistpanel.kap import items, legacy

from .conftest import xlsx_bytes

HEAD, UNIT = [None, "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "TL", "TL"]
FY = "01.01.2013 - 31.12.2013"


def parse(balance="31.12.2013", income=FY, cashflow=None, title="2013/Yıllık", income_title="Gelir Tablosu", extra=()):
    def table(name, period, *rows):
        return [[name], HEAD, *([["Dönem", period, None]] if period else []), UNIT, *rows]

    blocks = [*table("Bilanço", balance, ["TOPLAM VARLIKLAR", 900, 800]), *table(income_title, income, ["Hasılat", 150, 90]),
              *table("Nakit Akış Tablosu", cashflow, *extra, ["İşletme Faaliyetlerinden Nakit Akışları", 41, 32])]
    return legacy.parse_bytes(xlsx_bytes([[f"ÖRNEK / TEST , {title} [Solo] 20.02.2014 10:00:00"], *blocks]), "MT_TEST.xls")


def result(**kw):
    d = parse(**kw)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return d.filing_period_evidence.unique().tolist(), items.from_legacy(d).iloc[0]


@pytest.mark.parametrize("kw", [{}, {"cashflow": "31.12.2013"}, {"balance": None}, {"income": "31.12.2013"}, {"income": None},
                                {"cashflow": "GG.AA.YYYY - GG.AA.YYYY", "income": None}, {"income": "31.12.13"}])
def test_a_literal_year_end_anywhere_dates_the_annual_workbook(kw):
    evidence, r = result(**kw)
    assert evidence == ["dated"] and r.ytd_revenue == 150
    assert r.fy_income_interval == "2013-01-01/2013-12-31"


@pytest.mark.parametrize("income", [None, "2013", "GG.AA.YYYY"])
def test_template_text_is_not_a_date(income):
    evidence, r = result(balance=None, income=income)
    assert evidence == ["title_only"] and r.period_evidence == "file_header_only"
    assert r.ytd_revenue == 150 and r.ytd_cfo == 41 and pd.isna(r.fy_income_interval) and pd.isna(r.fy_cashflow_interval)


@pytest.mark.parametrize("kw", [
    {"income": "01.07.2013 - 31.12.2013"}, {"income": "3 Aylık"}, {"income": "01.10.2013 - 31.12.2013"}, {"balance": "30.09.2013"},
    {"balance": "31.12.2012"}, {"income": "01.06.2013 - 31.05.2014"}, {"income_title": "Gelir Tablosu (3 Aylık)"},
    {"income_title": "Gelir Tablosu 01.07.2013-31.12.2013"}, {"income_title": "Kapsamlı Gelir Tablosu - Üç Aylık"},
    {"extra": [["Hesap Dönemi", "01.07.2013 - 31.12.2013", None]]},
])
def test_one_contradiction_anywhere_stops_undated_statements_from_inheriting(kw):
    evidence, r = result(**kw)
    assert evidence == ["conflict"] and pd.isna(r.ytd_cfo) and pd.isna(r.fy_cashflow_interval) and pd.isna(r.period_evidence)
    assert r.total_assets == 900


def test_an_empty_table_with_a_partial_span_still_counts():
    d = legacy.parse_bytes(xlsx_bytes([
        ["ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"], ["Bilanço"], HEAD, ["Dönem", "31.12.2013", "31.12.2012"], UNIT,
        ["TOPLAM VARLIKLAR", 900, 800], ["Kapsamlı Gelir Tablosu"], HEAD, ["Dönem", "01.07.2013 - 31.12.2013", None], UNIT,
        ["Gelir Tablosu"], HEAD, UNIT, ["Hasılat", 150, 90]]), "MT_TEST.xls")
    assert d.filing_period_evidence.unique().tolist() == ["conflict"] and pd.isna(items.from_legacy(d).iloc[0].ytd_revenue)


def test_three_month_side_columns_and_annual_titles_are_no_contradiction():
    d = legacy.parse_bytes(xlsx_bytes([
        ["ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"], ["Gelir Tablosu (12 Aylık)"],
        [None, "Cari Dönem", "Önceki Dönem", "Cari Dönem 3 Aylık", "Önceki Dönem 3 Aylık"],
        ["Dönem", FY, "01.01.2012 - 31.12.2012", "01.10.2013 - 31.12.2013", "01.10.2012 - 31.12.2012"],
        ["Raporlama Birimi", "TL", "TL", "TL", "TL"], ["Hasılat", 150, 90, 40, 20]]), "MT_TEST.xls")
    assert d.filing_period_evidence.unique().tolist() == ["dated"] and items.from_legacy(d).iloc[0].ytd_revenue == 150


def test_quarterly_filings_do_not_carry_annual_evidence():
    d = parse(title="2013/6 Aylık", balance="30.06.2013", income="01.01.2013 - 30.06.2013")
    r = items.from_legacy(d).iloc[0]
    assert d.filing_period_evidence.unique().tolist() == ["dated"] and r.ytd_cfo == 41
    assert "period_evidence" not in r or pd.isna(r.period_evidence)
