"""Findings of the external audit of the 0.5.0 candidate, each with the case that must keep working."""
import io
import itertools
import warnings
import zipfile
from functools import partial

import numpy as np
import pandas as pd
import pytest
from openpyxl import Workbook

from bistpanel import actions, bulletin, cli, panel
from bistpanel.kap import html, items, legacy

from .conftest import xlsx_bytes

HEAD, UNIT = [None, "Cari Dönem", "Önceki Dönem"], ["Raporlama Birimi", "TL", "TL"]


def workbook(title, *blocks):
    return legacy.parse_bytes(xlsx_bytes([[f"ÖRNEK / TEST , {title} [Solo] 20.02.2014 10:00:00"], *itertools.chain(*blocks)]), "MT_TEST.xls")


def table(name, period, *rows, under=()):
    return [[name], *under, HEAD, *([["Dönem", *period]] if period else []), UNIT, *rows]


def balance(period, *rows, name="Bilanço"):
    return table(name, period, ["TOPLAM VARLIKLAR", 900, 700], *rows)


# ---------------------------------------------------------------- balance sheets dated outside the filing period
@pytest.mark.parametrize("title,period", [
    ("2012/Yıllık", ("31.03.2013", "31.03.2012")),  # special fiscal year
    ("2012/Yıllık", ("30.11.2012", "31.05.2012")),
    ("2012/6 Aylık", ("30.09.2012", "31.03.2012")),
    ("2012/6 Aylık", ("01.04.2012 - 30.09.2012", None)),
    ("2012/6 Aylık", ("30 Eylül 2012", None)),
    ("2012/6 Aylık", ("30.06.2011", "31.12.2010")),
    ("2012/6 Aylık", ("2012-09-30 00:00:00", None)),
])
def test_a_balance_sheet_of_another_date_is_not_put_into_the_filing_quarter(title, period):
    with pytest.warns(UserWarning, match="balance statement states another period"):
        d = workbook(title, balance(period, ["Ödenmiş Sermaye", 100, 100]))
    assert d.current.isna().all() and d.previous.isna().all() and set(d.current_tl_status) == {"unverified_period"}
    fields = items.from_legacy(d).iloc[0]
    assert pd.isna(fields.total_assets) and pd.isna(fields.paid_in_capital)


@pytest.mark.parametrize("period", [
    ("30.06.2012", "31.12.2011"), ("29.06.2012", None), ("30.06.12", None), ("GG.AA.YYYY", None), ("2012", None), None,
    ("01.01.2012 - 30.06.2012", None), ("01.01.-30.06.2012", None), ("30.06.2012", "30.06.2011"),
])
def test_an_ordinary_balance_sheet_date_keeps_the_amounts(period):
    d = workbook("2012/6 Aylık", balance(period))
    assert items.from_legacy(d).total_assets.item() == 900


def test_nothing_is_carried_back_to_2008_from_a_balance_sheet_of_another_date():
    with pytest.warns(UserWarning, match="another period"):
        d = workbook("2009/3 Aylık", balance(("31.08.2009", "31.05.2009")))
    assert items.from_legacy(d).total_assets.isna().all()


def test_the_comparative_date_alone_does_not_remove_a_2008_year_end():
    # Calendar-year filings of 2009Q1 often print 31.03.2008 above their year-end 2008 figures.
    d = workbook("2009/3 Aylık", balance(("31.03.2009", "31.03.2008")))
    f = items.from_legacy(d).set_index(["year", "quarter"]).total_assets
    assert f[2009, 1] == 900 and f[2008, 4] == 700


@pytest.mark.parametrize("own,profit,status,kept", [
    ("01.01.2012-30.09.2012", 55, "Dönem Karı (Zararı)", True),
    ("01.01.2012-30.09.2012", 55, "Ana Ortaklık Payları", True),
    ("01.01.2012-30.09.2012", 54, "Dönem Karı (Zararı)", False),  # another profit: another balance sheet
    ("01.01.2012-30.09.2012", 55, "Hasılat", False),
    ("30.09.2012", 55, "Dönem Karı (Zararı)", False),  # no explicit interval
    ("01.04.2012-30.09.2012", 55, "Dönem Karı (Zararı)", False),
])
def test_a_mistyped_date_is_overruled_only_by_the_same_profit_in_a_dated_income_statement(own, profit, status, kept):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        d = workbook("2012/9 Aylık", balance(("30.10.2012", "31.12.2011"), ["Net Dönem Karı/Zararı", 55, 40]),
                     table("Gelir Tablosu", (own, None), [status, profit, 30]))
        assets = items.from_legacy(d).total_assets.item()
    assert assets == 900 if kept else np.isnan(assets)


def test_a_zero_profit_proves_no_date():
    with pytest.warns(UserWarning, match="another period"):
        d = workbook("2012/9 Aylık", balance(("30.10.2012", None), ["Net Dönem Karı/Zararı", 0, 0]),
                     table("Gelir Tablosu", ("01.01.2012-30.09.2012", None), ["Dönem Karı (Zararı)", 0, 0]))
    assert d[d.section.eq("balance")].current.isna().all()


def test_flows_with_their_own_interval_survive_a_foreign_balance_sheet():
    with pytest.warns(UserWarning, match="another period"):
        d = workbook("2012/9 Aylık", balance(("31.12.2011", "31.12.2010")), table("Gelir Tablosu", ("01.01.2012-30.09.2012", None), ["Hasılat", 300, 200]))
    f = items.from_legacy(d).iloc[0]
    assert pd.isna(f.total_assets) and f.ytd_revenue == 300


@pytest.mark.parametrize("own,income,cashflow,kept", [
    (None, "01.06.2012-30.11.2012", "01.06.2012-30.11.2012", False),  # special fiscal year, balance-sheet date left blank
    ("GG.AA.YYYY", "01.06.2012-30.11.2012", None, False),
    ("30.06.2012", "01.06.2012-30.11.2012", None, True),
    (None, "01.06.2012-30.11.2012", "01.01.2012-30.06.2012", True),  # one statement confirms the filing period
    (None, "01.04.2012-30.06.2012", None, True),  # another span with the same end says nothing against the date
    (None, "30.11.2012", None, True),
    (None, "01.01.2011-30.06.2011", "30.06.2012", True),  # a plain end date confirms it as well
])
def test_an_undated_balance_sheet_shares_the_end_of_all_flow_statements(own, income, cashflow, kept):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        d = workbook("2012/6 Aylık", balance((own, None) if own else None), table("Gelir Tablosu", (income, None), ["Hasılat", 300, 200]),
                     table("Nakit Akış Tablosu", (cashflow, None), ["Amortisman", 41, 32]) if cashflow else ())
        assets = items.from_legacy(d).total_assets.item()
    assert assets == 900 if kept else np.isnan(assets)


@pytest.mark.parametrize("name,under,period,kept", [
    ("Bilanço (31.08.2009)", (), None, False),
    ("Bilanço", ([["Cari Dönem: 31.08.2009 Önceki Dönem: 31.05.2009"]]), None, False),
    ("Bilanço", ([["Cari Dönem: 31.03.2009 Önceki Dönem: 31.12.2008"]]), None, True),
    ("Bilanço", ([["Önceki Dönem: 31.12.2008"]]), None, True),
    ("Bilanço", ([["Finansal Tabloların Onaylanma Tarihi: 14.05.2009"]]), None, True),
    ("Bilanço", ([["Finansal Tabloların Yayımlanma Tarihi: 14.05.2009"]]), None, True),
    ("Bilanço (31.03.2009 - 31.12.2008)", (), None, True),  # two dates, no interval
    ("Bilanço (31.12.2008 - 31.03.2009)", (), None, True),
    ("Bilanço", ([["31 Mart 2009 - 31 Aralık 2008 Tarihli Bilanço"]]), None, True),
    ("Bilanço", ([["31.03.2009"], ["31.12.2008"]]), None, True),
    ("Bilanço (31.03.2009)", ([["31.12.2008 Tarihli Bilanço ile Karşılaştırmalı"]]), None, True),
    ("Bilanço", (), ("31.03.2009 - 31.12.2008", None), True),
    ("Bilanço", ([["31.08.2009 Tarihli Bilanço"]]), None, False),
    ("Bilanço (31.03.2009 ve 31.12.2008)", (), None, True),
    ("Bilanço (31.12.2008)", (), ("31.03.2009", "31.12.2008"), True),  # a title left from the last filing
    ("Bilanço (31.03.2009)", (), ("31.08.2009", "31.05.2009"), False),
])
def test_a_date_in_the_balance_sheet_title_counts_where_the_column_has_none(name, under, period, kept):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        d = workbook("2009/3 Aylık", table(name, period, ["TOPLAM VARLIKLAR", 900, 700], under=under))
    assert items.from_legacy(d).total_assets.iloc[0] == 900 if kept else d.current.isna().all()


# ---------------------------------------------------------------- spans stated by a flow statement's own heading
@pytest.mark.parametrize("said", ["Mart 2013", "31.Mart.2013", "31-3-2013", "2013/3", "03.2013", "31 03 2013", "Eylül 2012", "2013", "30092012", "30/09/2012"])
def test_a_contradicting_date_counts_in_any_spelling(said):
    with pytest.warns(UserWarning, match="another period"):
        assert workbook("2012/6 Aylık", balance((said, None))).current.isna().all()


@pytest.mark.parametrize("said", ["Haziran 2012", "30.Haziran.2012", "30-6-2012", "2012/6", "06.2012", "30 06 2012", "2012/2", "30062012", "2012/II"])
def test_the_filing_month_counts_in_any_spelling(said):
    assert workbook("2012/6 Aylık", balance((said, None))).current.tolist() == [900]


@pytest.mark.parametrize("title,count,flows", [
    ("2012/6 Aylık", "6 Aylık", "01.06.2012-30.11.2012"), ("2012/6 Aylık", "Yarı Yıllık", "01.06.2012-30.11.2012"),
    ("2012/Yıllık", "12 Aylık", "01.06.2012-31.05.2013"), ("2009/3 Aylık", "3 Aylık", "01.06.2009-31.08.2009"),
])
def test_a_number_of_months_does_not_date_a_balance_sheet(title, count, flows):
    with pytest.warns(UserWarning, match="balance statement states another period"):
        d = workbook(title, balance(None), table(f"Gelir Tablosu ({count})", (flows, None), ["Hasılat", 300, 200]))
    assert items.from_legacy(d).total_assets.isna().all()


@pytest.mark.parametrize("title,said,kept", [
    ("2012/9 Aylık", "2012/3", True), ("2012/9 Aylık", "2012/3. Çeyrek", True), ("2012/9 Aylık", "2012 / 3 Dönem", True), ("2012/9 Aylık", "2012/9", True),
    ("2012/3 Aylık", "1/2012", True), ("2012/Yıllık", "4/2012", True), ("2012/9 Aylık", "2012/06", False), ("2012/9 Aylık", "2012/03", False),
    ("2012/9 Aylık", "2011/3", False), ("2012/9 Aylık", "2012/2", False), ("2012/9 Aylık", "2012 Mayıs", False), ("2012/9 Aylık", "Mayıs/2012", False),
    ("2012/9 Aylık", "31 Mayıs", False), ("2012/9 Aylık", "Eylül", True), ("2012/9 Aylık", "Ocak-Eylül", True),
])
def test_year_and_quarter_notation_is_not_misread_as_a_month(title, said, kept):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        d = workbook(title, balance((said, None)))
    assert (d.current.tolist() == [900]) if kept else d.current.isna().all()


def test_a_dated_title_keeps_its_balance_sheet_beside_a_stale_cash_flow():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name, income in (("Bilanço (30.06.2012)", "Gelir Tablosu"), ("Bilanço", "Gelir Tablosu (01.01.2012-30.06.2012)"), ("Bilanço", "Gelir Tablosu (Ocak - Haziran 2012)")):
            d = workbook("2012/6 Aylık", balance(None, name=name), table(income, None, ["Hasılat", 300, 200]),
                         table("Nakit Akış Tablosu", ("01.01.2011-30.06.2010", None), ["Amortisman", 41, 32]),
                         table("Nakit Akış Tablosu", ("01.01.2011-30.06.2011", None), ["Amortisman", 41, 32]))
            assert items.from_legacy(d).total_assets.item() == 900


@pytest.mark.parametrize("lines", [
    ["Cari Dönem: 01.01.2012 - 30.09.2012", "Karşılaştırmalı Dönem: 01.01.2011 - 30.09.2011"], ["01.01.2011 - 30.09.2011", "01.01.2012 - 30.09.2012"],
    ["01.01.2012 - 30.09.2012 Dönemine Ait", "01.07.2012 - 30.09.2012 Dönemi"], ["9 Aylık", "3 Aylık"],
    ["30.09.2012 - 30.09.2011"], ["30.09.2011 - 30.09.2012 Dönemleri"], ["30.09.2012 / 30.09.2011"], ["Eylül 2012 - Eylül 2011"], ["9 (Dokuz) Aylık"],
    ["Cari Dönem: 01.01.2012 - 30.09.2012 Önceki Dönem: 01.01.2011 - 30.09.2011"], ["Önceki Dönem (01.01.2011 - 30.09.2011) Cari Dönem (01.01.2012 - 30.09.2012)"],
    ["Geçmiş Dönem: 01.01.2011 - 30.09.2011"], ["02.01.2012 - 28.09.2012"], ["01.01.2012 - 30.09.2012 / 01.01.2011 - 30.09.2011"],
    ["01.01.2012/30.09.2012 - 01.01.2011/30.09.2011"], ["Dokuz (9) Aylık"], ["(9) Aylık"],
    ["01.01.2012/30.09.2012"], ["Ocak 2012 - Eylül 2012"], ["01.01.2012 ile 30.09.2012 arası"], ["Bağımsız Denetimden Geçmemiş 01.01.2012 - 30.09.2012"],
])
@pytest.mark.parametrize("in_title", [False, True])
@pytest.mark.parametrize("period", [None, ("GG.AA.YYYY", None), ("30.09.2012", "30.09.2011")])
def test_a_heading_is_read_as_a_whole(lines, in_title, period):
    name, under = (f"Gelir Tablosu ({lines[0]})", lines[1:]) if in_title else ("Gelir Tablosu", lines)
    d = workbook("2012/9 Aylık", balance(("30.09.2012", None)), table(name, period, ["Hasılat", 300, 200], under=[[x] for x in under]))
    assert items.from_legacy(d).ytd_revenue.item() == 300


@pytest.mark.parametrize("line", ["Bağımsız Denetimden Geçmemiş 01.07.2012 - 30.09.2012", "(01.07.2012 - 30.09.2012) Konsolide", "01.07.2012/30.09.2012",
                                  "01.07.2012 ile 30.09.2012 arası", "Temmuz 2012 - Eylül 2012", "3 (Üç) Aylık", "Üç (3) Aylık", "(3) Aylık",
                                  "Cari Dönem: 01.07.2012 - 30.09.2012 Önceki Dönem: 01.07.2011 - 30.09.2011",
                                  "Önceki Dönem (01.07.2011 - 30.09.2011) Cari Dönem (01.07.2012 - 30.09.2012)", "01.07.2012 ila 30.09.2012",
                                  "01.07.2012 - 30.09.2012 / 01.07.2011 - 30.09.2011", "01.07.2012/30.09.2012 - 01.07.2011/30.09.2011",
                                  "30.06.2012 - 30.09.2012", "01.07.2012 -- 30.09.2012", "01.07.2012_30.09.2012"])
@pytest.mark.parametrize("title,evidence", [("2012/9 Aylık", "conflict"), ("2012/Yıllık", "conflict")])
def test_another_span_beside_other_words_still_counts(line, title, evidence):
    with pytest.warns(UserWarning, match="another period"):
        d = workbook(title, table("Gelir Tablosu", None, ["Hasılat", 300, 200], under=[[line]]))
    assert d.current.isna().all() and set(d.filing_period_evidence) == {evidence}


OTHER_9M = ["01.07.2012 - 30.09.2012", "1 Temmuz - 30 Eylül 2012", "3 Aylık", "Temmuz - Eylül 2012", "01.07-30.09.2012", "Üç Aylık", "6 Aylık", "Yarı Yıllık",
            "01.01.2012 - 30.06.2012"]


@pytest.mark.parametrize("said", OTHER_9M)
@pytest.mark.parametrize("place", ["title", "below title", "below header"])
def test_a_nine_month_filing_does_not_take_another_span_as_year_to_date(said, place):
    income = table("Gelir Tablosu", None, ["Hasılat", 300, 200])
    if place == "title":
        income[0] = [f"Gelir Tablosu ({said})"]
    else:
        income.insert(1 if place == "below title" else 2, [f"{said} Dönemine Ait Gelir Tablosu"])
    with pytest.warns(UserWarning, match="income statement states another period"):
        d = workbook("2012/9 Aylık", balance(("30.09.2012", None)), income)
    f = items.from_legacy(d).iloc[0]
    assert pd.isna(f.ytd_revenue) and f.total_assets == 900


@pytest.mark.parametrize("said", ["01.01.2012 - 30.09.2012", "9 Aylık", "Dokuz Aylık", "Ocak - Eylül 2012", "30.09.2012 Tarihinde Sona Eren 9 Aylık", "2012",
                                  "01.01.2012 - 30.09.2012 ve 01.07.2012 - 30.09.2012", "9 Aylık ve 3 Aylık", "30.09.2012", "Bin TL", "Bağımsız Denetimden Geçmemiş"])
@pytest.mark.parametrize("below", [False, True])
def test_a_heading_that_names_the_filing_span_changes_nothing(said, below):
    income = table("Gelir Tablosu" if below else f"Gelir Tablosu ({said})", None, ["Hasılat", 300, 200], under=[[f"{said} Dönemine Ait Gelir Tablosu"]] if below else ())
    assert items.from_legacy(workbook("2012/9 Aylık", income)).ytd_revenue.item() == 300


def test_a_subheading_with_half_a_year_does_not_become_a_trailing_year():
    with pytest.warns(UserWarning, match="another period"):
        d = workbook("2013/Yıllık", balance(("31.12.2013", "31.12.2012")),
                     table("Gelir Tablosu", None, ["Hasılat", 150, 100], under=[["01.07.2013 - 31.12.2013 Dönemine Ait Gelir Tablosu"]]))
    f = items.from_legacy(d)
    assert f.ytd_revenue.isna().all() and f.total_assets.item() == 900
    assert panel.quarterly_panel(f, fix_units=False).ttm_revenue.isna().all()


def test_an_explicit_column_interval_outranks_a_stale_heading():
    d = workbook("2012/9 Aylık", table("Gelir Tablosu (3 Aylık)", ("01.01.2012 - 30.09.2012", None), ["Hasılat", 300, 200]))
    assert items.from_legacy(d).ytd_revenue.item() == 300


def test_a_contradiction_stays_with_its_own_statement_in_an_interim_filing():
    with pytest.warns(UserWarning, match="another period"):
        d = workbook("2012/9 Aylık", table("Gelir Tablosu (3 Aylık)", None, ["Hasılat", 300, 200]),
                     table("Nakit Akış Tablosu", None, ["İşletme Faaliyetlerinden Nakit Akışları", 41, 32]))
    f = items.from_legacy(d).iloc[0]
    assert pd.isna(f.ytd_revenue) and f.ytd_cfo == 41 and set(d.filing_period_evidence) == {"conflict"}


@pytest.mark.parametrize("label", ["3 Aylık Mevduat Faizleri", "Kira (01.07.2012 - 30.09.2012)"])
def test_items_mentioning_a_span_are_no_heading(label):
    d = workbook("2012/9 Aylık", table("Gelir Tablosu", None, [label, 5, 4], ["Hasılat", 300, 200]))
    assert items.from_legacy(d).ytd_revenue.item() == 300


# ---------------------------------------------------------------- contradictory units, partial gross profit
@pytest.mark.parametrize("first,second", [("TL", "Bin TL"), ("Bin TL", "TL"), ("TL", "USD"), ("TL", "")])
def test_a_column_with_two_units_supplies_no_amount(first, second):
    rows = [["Bilanço"], HEAD, ["Dönem", "30.06.2012", "31.12.2011"], ["Raporlama Birimi", first, "TL"], ["Raporlama Birimi", second, "TL"],
            ["TOPLAM VARLIKLAR", 250, 200]]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        d = workbook("2012/6 Aylık", rows)
        assert items.from_legacy(d).total_assets.isna().all()
    assert d.current.isna().all() and d.previous.tolist() == [200]  # the other column is unambiguous


def test_a_second_unit_after_the_amounts_makes_all_of_them_doubtful():
    with pytest.warns(UserWarning, match="contradictory reporting units"):
        d = workbook("2012/6 Aylık", [["Bilanço"], HEAD, UNIT, ["TOPLAM VARLIKLAR", 250, 200], ["Raporlama Birimi", "Bin TL", "TL"], ["Stoklar", 5, 4]])
    assert d.current.isna().all() and d.previous.tolist() == [200, 4]


def test_a_repeated_header_opens_a_block_with_its_own_unit():
    d = workbook("2012/6 Aylık", [["Bilanço"], HEAD, UNIT, ["TOPLAM VARLIKLAR", 250, 200], HEAD, ["Raporlama Birimi", "Bin TL", "TL"], ["Stoklar", 5, 4]])
    assert d.current.tolist() == [250, 5000]


def test_a_repeated_header_without_a_unit_does_not_settle_a_contradiction():
    with pytest.warns(UserWarning, match="contradictory reporting units"):
        d = workbook("2012/6 Aylık", [["Bilanço"], HEAD, UNIT, ["Raporlama Birimi", "Bin TL", "TL"], HEAD, ["TOPLAM VARLIKLAR", 250, 200]])
    assert d.current.isna().all() and d.previous.tolist() == [200]


def test_a_repeated_identical_unit_is_no_contradiction():
    d = workbook("2012/6 Aylık", [["Bilanço"], HEAD, UNIT, UNIT, ["TOPLAM VARLIKLAR", 250, 200]])
    assert items.from_legacy(d).total_assets.item() == 250


def gross(*rows):
    def tr(*cells):
        return "<tr>" + "".join(f"<td>{x}</td>" for x in cells) + "</tr>"

    body = tr("Sunum Para Birimi", "TL") + tr("Finansal Tablo Niteliği", "Konsolide") + tr("", "Kar veya Zarar Tablosu")
    body += tr("", "Kalem", "Dipnot", "Cari Dönem 01.01.2021 - 30.06.2021", "Önceki Dönem 01.01.2020 - 30.06.2020")
    body += "".join(tr("", label, "", *amounts) for label, *amounts in rows)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return items.from_html(html.parse_bytes(f"<html><body><table>{body}</table></body></html>".encode(), "TEST_701_2021_2.xls")).ytd_gross_profit.item()


TRADE, FINANCE, TOTAL = "TİCARİ FAALİYETLERDEN BRÜT KAR (ZARAR)", "FİNANS SEKTÖRÜ FAALİYETLERİNDEN BRÜT KAR (ZARAR)", "BRÜT KAR (ZARAR)"


def test_the_trading_subtotal_is_no_total_beside_a_financial_one():
    assert np.isnan(gross((TRADE, 80, 60), (FINANCE, 20, 10)))
    assert np.isnan(gross((TRADE, 80, 60), (FINANCE, 80, 10)))
    assert np.isnan(gross((TRADE, 0, 0), (FINANCE, 80, 10)))
    assert np.isnan(gross((TRADE, 0, 0), (FINANCE, 80, 10), (TOTAL, 0, 0)))
    assert gross((TRADE, 0, 0), (FINANCE, 0, 0), (TOTAL, 0, 0)) == 0
    assert gross((TRADE, 80, 60)) == 80
    assert gross((TRADE, 80, 60), (FINANCE, 0, 0)) == 80
    assert gross((TRADE, 80, 60), (FINANCE, 0, 10)) == 80  # each column is judged on its own
    assert gross((TRADE, 80, 60), (FINANCE, 20, 10), (TOTAL, 100, 70)) == 100


# ---------------------------------------------------------------- capital stated twice for a quarter
def quotes(*closes, start="2021-04-01"):
    return pd.DataFrame({"date": pd.bdate_range(start, periods=len(closes)), "close": np.array(closes, dtype=float)})


def capital(*rows):
    return pd.DataFrame(rows, columns=["year", "quarter", "paid_in_capital"]).assign(ytd_dividends_paid=0.0)


@pytest.mark.parametrize("mode", ["missing", "infer"])
@pytest.mark.parametrize("rows", [
    [(2021, 1, 100), (2021, 2, 100), (2021, 2, 200)],
    [(2021, 1, 100), (2021, 2, 100), (2021, 2, 100_000), (2021, 3, 100)],
    [(2021, 1, 100), (2021, 1, 200), (2021, 2, 200)],
    [(2021, 1, 200), (2021, 2, 200), (2021, 2, 100), (2021, 3, 100)],
])
def test_the_order_of_contradicting_filings_changes_nothing(rows, mode):
    results = []
    for order in itertools.permutations(rows):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            d, events = actions.adjust_firm(quotes(100, 50, 51), capital(*order), unverified_increases=mode)
        assert d.ret.iloc[1:].isna().all() and d.shares.isna().all() and any("conflicting paid-in capital" in e[4] for e in events)
        results.append((d, events))
    for d, events in results[1:]:
        pd.testing.assert_frame_equal(d, results[0][0])
        assert str(events) == str(results[0][1])


@pytest.mark.parametrize("mode", ["missing", "infer"])
def test_a_single_disputed_quarter_is_no_evidence_of_an_unchanged_capital(mode):
    for rows in ([(2021, 1, 100), (2021, 1, 200)], [(2021, 1, 200), (2021, 1, 100)]):
        d, events = actions.adjust_firm(quotes(100, 50), capital(*rows), unverified_increases=mode)
        assert pd.isna(d.ret.iloc[1]) and d.shares.isna().all() and len(events) == 1


def test_equal_copies_of_a_quarter_are_no_dispute():
    rows = [(2021, 1, 100), (2021, 2, 100), (2021, 2, 100)]
    d, events = actions.adjust_firm(quotes(100, 101), capital(*rows))
    assert d.ret.iloc[1] == pytest.approx(0.01) and events == [] and d.shares.eq(100).all()


def test_returns_far_from_the_disputed_quarter_are_kept():
    rows = [(2018, 1, 100), (2018, 2, 100), (2018, 2, 200), (2018, 3, 100), *((y, q, 100) for y in (2019, 2020) for q in (1, 2, 3, 4))]
    d, _ = actions.adjust_firm(quotes(100, 101, start="2020-06-01"), capital(*rows))
    assert d.ret.iloc[1] == pytest.approx(0.01) and d.shares.eq(100).all()


# ---------------------------------------------------------------- bulletins
COLUMNS = ["İŞLEM KODU", "ÖNCEKİ KAPANIŞ", "AÇILIŞ FİYATI", "EN DÜŞÜK", "EN YÜKSEK", "KAPANIŞ FİYATI", "TOPLAM İŞLEM HACMİ", "TOPLAM İŞLEM MİKTARI",
           "AĞIRLIKLI ORTALAMA FİYAT", "GÜNLÜK AĞIRLIKLI ORTALAMA FİYAT"]


def book(sheet, row, extra=None):
    w = Workbook()
    w.active.title = sheet
    w.active.append([*COLUMNS, *([extra] if extra else [])])
    w.active.append(["TEST.E", *row])
    out = io.BytesIO()
    w.save(out)
    return pack("seans.xlsx", out.getvalue())


def pack(name, body):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(name, body)
    return out.getvalue()


@pytest.mark.parametrize("extra", ["ÖNCEKİ KAPANIŞ FİYATINA GÖRE DEĞİŞİM (%)", "ÖNCEKİ KAPANIŞA GÖRE DEĞİŞİM", "% FARK (ÖNCEKİ KAPANIŞ)",
                                   "ÖNCEKİ KAPANIŞA GÖRE DEĞİŞİKLİK", "ÖNCEKİ KAPANIŞA GÖRE DEĞ.", "ÖNCEKİ KAPANIŞA GÖRE ARTIŞ/AZALIŞ", "ÖNCEKİ KAPANIŞA GÖRE GETİRİ"])
def test_a_change_against_the_previous_close_is_no_price(tmp_path, extra):
    for s, row in enumerate([[9.9, 10, 10, 10, 10, 100, 10, 10, 10, 1.01], [10, 11, 11, 11, 11, 110, 10, 11, 10.5, 10]], 1):
        (tmp_path / f"thb20110607{s}.zip").write_bytes(book(f"N{s}-1", row, extra))
    day, bad = bulletin.parse_dir(tmp_path)
    assert bad == [] and day.prev.tolist() == [9.9] and day.close.tolist() == [11] and day.session_issue.isna().all()


AM, PM = [9.9, 10, 10, 10, 10, 100, 10, 10, 10], [10, 11, 11, 11, 11, 110, 10, 11, 10.5]


@pytest.mark.parametrize("good", ["1", "2"])
@pytest.mark.parametrize("answer,counts", [
    ("FAIL", {"downloaded": 0, "missing": 0, "skipped": 0, "failed": 1}),
    (None, {"downloaded": 1, "missing": 0, "skipped": 0, "failed": 0}),  # a confirmed 404 stays no error
])
def test_a_failed_session_fails_the_day_but_keeps_the_good_file(tmp_path, monkeypatch, good, answer, counts):
    body = book(f"N{good}-1", AM if good == "1" else PM)
    fetch = lambda url: body if url.endswith(f"{good}.zip") else answer  # noqa: E731
    seen = []
    local = partial(bulletin.download, fetch=fetch, min_wait=0, max_wait=0)
    monkeypatch.setattr(bulletin, "download", lambda *a: seen.append(local(*a)) or seen[-1])
    code = cli.main(["bulletin-download", "--start", "2011-06-07", "--end", "2011-06-07", "--dest", str(tmp_path)])
    assert seen == [counts] and (code != 0) is bool(counts["failed"])
    assert (tmp_path / f"thb20110607{good}.zip").read_bytes() == body and not (tmp_path / "missing.txt").exists()


def csv(*rows):
    head = "İŞLEM KODU;ÖNCEKİ KAPANIŞ FİYATI;KAPANIŞ FİYATI;TOPLAM İŞLEM ADEDİ\nCODE;PREV;CLOSE;VOLUME\n"
    return pack("gun.csv", (head + "".join(";".join(map(str, r)) + "\n" for r in rows)).encode())


def csv_day(tmp_path, first, second):
    (tmp_path / "thb202103021.zip").write_bytes(first)
    (tmp_path / "thb202103022.zip").write_bytes(second)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        day, bad = bulletin.parse_dir(tmp_path)
    assert bad == []
    return day.set_index("code").sort_index()


def test_contradicting_csv_files_of_one_day_leave_only_the_disputed_share_empty(tmp_path):
    a, b = csv(("AAAA.E", 9, 10, 200), ("BBBB.E", 5, 6, 10)), csv(("AAAA.E", 9, 15, 200), ("BBBB.E", 5, 6, 10), ("CCCC.E", 1, 2, 3))
    one, other = csv_day(tmp_path, a, b), csv_day(tmp_path, b, a)
    pd.testing.assert_frame_equal(one, other, check_like=True)
    assert one.loc["AAAA.E", ["prev", "close", "volume"]].isna().all() and one.loc["AAAA.E", "session_issue"] == "file_conflict"
    assert one.loc["BBBB.E", "close"] == 6 and one.loc["CCCC.E", "close"] == 2 and one.session_issue.notna().sum() == 1


def test_a_blank_against_a_value_depends_on_no_file_order(tmp_path):
    a, b = csv(("AAAA.E", 9, 10, 200), ("BBBB.E", 5, 6, 10)), csv(("AAAA.E", 9, "", 200), ("BBBB.E", 5, 6, 10))
    one, other = csv_day(tmp_path, a, b), csv_day(tmp_path, b, a)
    pd.testing.assert_frame_equal(one, other)
    assert one.loc["AAAA.E", "session_issue"] == "file_conflict" and one.loc["BBBB.E", "close"] == 6


def test_a_column_missing_from_one_file_is_no_contradiction(tmp_path):
    a = csv(("AAAA.E", 9, 10, 200), ("BBBB.E", 5, 6, 10))
    b = pack("gun.csv", "İŞLEM KODU;KAPANIŞ FİYATI;TOPLAM İŞLEM ADEDİ\nCODE;CLOSE;VOLUME\nAAAA.E;10;200\nBBBB.E;7;10\n".encode())
    one, other = csv_day(tmp_path, a, b), csv_day(tmp_path, b, a)
    pd.testing.assert_frame_equal(one, other)
    assert one.loc["AAAA.E", ["prev", "close", "volume"]].tolist() == [9, 10, 200] and pd.isna(one.loc["AAAA.E", "session_issue"])
    assert one.loc["BBBB.E", ["prev", "close"]].isna().all() and one.loc["BBBB.E", "session_issue"] == "file_conflict"


def test_identical_csv_files_of_one_day_count_once(tmp_path):
    body = csv(("AAAA.E", 9, 10, 200))
    day = csv_day(tmp_path, body, body)
    assert day.close.tolist() == [10] and day.session_issue.isna().all()
