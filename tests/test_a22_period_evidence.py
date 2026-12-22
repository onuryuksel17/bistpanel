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
    {"extra": [["Hesap Dönemi", "01.07.2013 - 31.12.2013", None]]}, {"extra": [["1 Temmuz - 31 Aralık 2013"]]},
    {"extra": [["Tarih", "30.09.2013", None]]}, {"income_title": "Gelir Tablosu 1 Temmuz - 31 Aralık 2013"},
    {"income_title": "Gelir Tablosu (6-Aylık)"}, {"income_title": "Gelir Tablosu (6Aylık)"}, {"income_title": "Gelir Tablosu (30.09.2013)"},
    {"income": "01.07 - 31.12.2013"}, {"income": "01072013-31122013"}, {"balance": "30 Eylül 2013"},
])
def test_one_contradiction_anywhere_stops_undated_statements_from_inheriting(kw):
    evidence, r = result(**kw)
    assert evidence == ["conflict"] and pd.isna(r.ytd_cfo) and pd.isna(r.fy_cashflow_interval) and pd.isna(r.period_evidence)
    # A balance sheet of another date is withheld itself; any other contradiction leaves it alone.
    assert pd.isna(r.total_assets) if "balance" in kw else r.total_assets == 900


@pytest.mark.parametrize("rows", [
    [["Dönem", "01.07.2013 - 31.12.2013", "01.07.2012 - 31.12.2012"], HEAD],
    [[None, "Cari Dönem 01.07.2013 - 31.12.2013", "Önceki Dönem 01.07.2012 - 31.12.2012"], HEAD],
    [["01.07.2013 - 31.12.2013"], HEAD], [HEAD, ["01.07.2013 - 31.12.2013 dönemi"]],
])
def test_a_partial_span_outside_the_period_row_counts(rows):
    d = legacy.parse_bytes(xlsx_bytes([
        ["ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"], ["Bilanço"], HEAD, ["Dönem", "31.12.2013", "31.12.2012"], UNIT,
        ["TOPLAM VARLIKLAR", 900, 800], ["Gelir Tablosu"], *rows, UNIT, ["Hasılat", 150, 90],
        ["Nakit Akış Tablosu"], HEAD, UNIT, ["İşletme Faaliyetlerinden Nakit Akışları", 41, 32]]), "MT_TEST.xls")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = items.from_legacy(d).iloc[0]
    assert pd.isna(r.ytd_revenue) and pd.isna(r.ytd_cfo) and r.total_assets == 900


@pytest.mark.parametrize("span,ok", [("01.01.2013 - 31.12.2013", True), ("01.01.2012 - 31.12.2012", True), ("01.07.2013 - 31.12.2013", False)])
def test_the_unread_equity_statement_can_contradict(span, ok):
    d = legacy.parse_bytes(xlsx_bytes([
        ["ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"], ["Bilanço"], HEAD, ["Dönem", "31.12.2013", "31.12.2012"], UNIT,
        ["TOPLAM VARLIKLAR", 900, 800], ["Gelir Tablosu"], HEAD, UNIT, ["Hasılat", 150, 90],
        ["Özsermaye Değişim Tablosu"], ["Dönem", span], ["30.06.2013 bakiyesi", 5]]), "MT_TEST.xls")
    assert d.filing_period_evidence.unique().tolist() == ["dated" if ok else "conflict"]


@pytest.mark.parametrize("label", ["17.06.2013 tarihli temettü ödemesi", "31.03.2013 vadeli borçlar", "Kira 01.04.2012"])
def test_dates_inside_ordinary_items_say_nothing_about_the_period(label):
    evidence, r = result(extra=[[label, 7, 5]])
    assert evidence == ["dated"] and r.ytd_cfo == 41


@pytest.mark.parametrize("rows", [
    [["Dönem", "01.07.2013 - 31.12.2013"]], [["01.07.2013 - 31.12.2013 Hesap Dönemi"]], [["Hesap Dönemi: 6 Aylık"]],
])
def test_a_span_stated_above_the_first_statement_counts(rows):
    d = legacy.parse_bytes(xlsx_bytes([
        ["ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"], *rows, ["Bilanço"], HEAD, ["Dönem", "31.12.2013", "31.12.2012"], UNIT,
        ["TOPLAM VARLIKLAR", 900, 800], ["Gelir Tablosu"], HEAD, UNIT, ["Hasılat", 150, 90]]), "MT_TEST.xls")
    assert d.filing_period_evidence.unique().tolist() == ["conflict"]


@pytest.mark.parametrize("said", [
    "01-07-2013 / 31-12-2013", "2013-07-01 - 2013-12-31", "Temmuz - Aralık 2013", "1 Temmuz 2013 ile 31 Aralık 2013 arası",
    "01.07.2013 31.12.2013", "30-09-2013", "2013/9", "6 Ay", "Son 3 Ay", "2. Yarıyıl", "4. Çeyrek",
])
def test_a_title_mentioning_a_period_in_unread_words_is_not_annual(said):
    evidence, r = result(income=None, income_title=f"Gelir Tablosu {said}")
    assert evidence == ["conflict"] and pd.isna(r.ytd_revenue) and pd.isna(r.ytd_cfo)


@pytest.mark.parametrize("title", ["Gelir Tablosu (Bin TL)", "Gelir Tablosu 2013", "Gelir Tablosu (1.000 TL)", "Gelir Tablosu (Yıllık)",
                                   "Gelir Tablosu 01.01.2013 31.12.2013", "Gelir Tablosu 2013-12-31"])
def test_ordinary_titles_stay_annual(title):
    evidence, r = result(income=None, income_title=title)
    assert evidence == ["dated"] and r.ytd_revenue == 150 and r.ytd_cfo == 41


@pytest.mark.parametrize("said,evidence", [("Son Altı Ay", "conflict"), ("İkinci Yarıyıl", "conflict"), ("12 Aylık", "dated"), ("Yıllık", "dated")])
def test_period_cell_in_words(said, evidence):
    assert result(income=said)[0] == [evidence]


@pytest.mark.parametrize("said", ["1 Temmuz - 31 Aralık", "01.07 - 31.12", "30 Eylül", "31.12.2013 (Son Altı Ay)", "31.12.2013 - 3 Ay",
                                  "31.12.2013 2. Yarıyıl"])
def test_a_year_end_beside_unread_words_does_not_make_them_annual(said):
    evidence, r = result(income=said)
    assert evidence == ["conflict"] and pd.isna(r.ytd_cfo)
    evidence, r = result(income=None, income_title=f"Gelir Tablosu ({said})")
    assert evidence == ["conflict"] and pd.isna(r.ytd_revenue) and pd.isna(r.ytd_cfo)


@pytest.mark.parametrize("label", ["Raporlama Dönemi", "Finansal Tablo Dönemi", "Ait Olduğu Dönem", None])
@pytest.mark.parametrize("cell", ["01.07.2013 - 31.12.2013", "6 Aylık", "Bağımsız Denetimden Geçmiş 01.07.2013 - 31.12.2013",
                                  "Temmuz - Aralık 2013", "2. Yarıyıl (Denetimden Geçmiş)", "Bağımsız Denetimden Geçmiş 30.09.2013"])
def test_a_partial_span_in_the_current_column_counts_under_any_label(label, cell):
    evidence, r = result(extra=[[label, cell, None]])
    assert evidence == ["conflict"] and pd.isna(r.ytd_cfo)


@pytest.mark.parametrize("label", ["Raporlama Dönemi", "Ait Olduğu Dönem", "Dönem", None])
@pytest.mark.parametrize("cell", ["6Aylık", "3AYLIK", "6Ay", "Altıaylık", "Bağımsız Denetimden Geçmiş 6Aylık"])
def test_a_span_written_without_a_space_counts(label, cell):
    evidence, r = result(income=None, extra=[[label, cell, None]])
    assert evidence == ["conflict"] and pd.isna(r.ytd_revenue) and pd.isna(r.ytd_cfo)


@pytest.mark.parametrize("label", ["Raporlama Dönemi", "Dönem", None])
@pytest.mark.parametrize("first,second", [
    ("31.12.2013", "01.07.2013 - 31.12.2013"), ("31.12.2013", "6 Aylık"), ("31.12.2012", "01.07.2013 - 31.12.2013"),
    ("Denetimden Geçmiş 31.12.2013", "01.07.2013 - 31.12.2013"),
])
def test_a_date_does_not_hide_the_partial_span_beside_it(label, first, second):
    d = legacy.parse_bytes(xlsx_bytes([
        ["ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"], ["Bilanço"], HEAD, ["Dönem", "31.12.2013", "31.12.2012"], UNIT,
        ["TOPLAM VARLIKLAR", 900, 800], ["Gelir Tablosu"], [label, first, second], HEAD, UNIT, ["Hasılat", 150, 90]]), "MT_TEST.xls")
    assert d.filing_period_evidence.unique().tolist() == ["conflict"] and pd.isna(items.from_legacy(d).iloc[0].ytd_revenue)


@pytest.mark.parametrize("amount", [-12104567, 12104567, "12.104.567"])
def test_an_amount_that_looks_like_a_compact_date_is_an_amount(amount):
    evidence, r = result(extra=[["Cari Dönem Vergi Gideri", amount, 5]])
    assert evidence == ["dated"] and r.ytd_cfo == 41


@pytest.mark.parametrize("label", ["Kredi (01.03.2010 - 01.03.2015)", "Vadesi 3 Aylık Mevduatlar", "Hisse Başına Kazanç (3 Aylık)"])
@pytest.mark.parametrize("amounts", [(7, 5), (None, None)])
def test_items_that_mention_a_span_are_not_period_statements(label, amounts):
    evidence, r = result(extra=[[label, *amounts]])
    assert evidence == ["dated"] and r.ytd_cfo == 41


def test_a_three_month_column_above_a_plain_header_is_not_the_year():
    evidence, _ = result(income=None)
    assert evidence == ["dated"]
    d = legacy.parse_bytes(xlsx_bytes([
        ["ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"], ["Gelir Tablosu"], [None, "01.10.2013 - 31.12.2013", FY], HEAD, UNIT,
        ["Hasılat", 40, 150]]), "MT_TEST.xls")
    assert d.filing_period_evidence.unique().tolist() == ["conflict"] and pd.isna(items.from_legacy(d).iloc[0].ytd_revenue)


@pytest.mark.parametrize("cite,title,name", [
    ("ÖRNEK / TEST , 2013/9 Aylık [Solo] 10.11.2013 10:00:00", "ÖRNEK / TEST , 2013 / Yıllık [Solo]", "MT_TEST.xls"),
    ("BAĞLI A.Ş. / BAGLI , 2013/Yıllık [Solo] 10.11.2013 10:00:00", "başlık yok", "MT_TEST.xls"),
])
def test_an_annex_citing_another_filing_is_not_the_identity(cite, title, name):
    d = legacy.parse_bytes(xlsx_bytes([["BORSA İSTANBUL A.Ş. [TEST]"], [cite], [title], ["Bilanço"], HEAD, ["Dönem", "31.12.2013", "31.12.2012"], UNIT,
                                       ["TOPLAM VARLIKLAR", 900, 800]]), name)
    assert items.from_legacy(d).empty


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


@pytest.mark.parametrize("second,code", [(None, "TEST"), ("same", "TEST"), ("ÖRNEK / TEST , 2012/Yıllık [Solo] 20.02.2013 10:00:00", None)])
def test_identity_below_a_list_of_annexes_is_read_only_if_it_is_unique(second, code):
    title = "ÖRNEK / TEST , 2013/Yıllık [Solo] 20.02.2014 10:00:00"
    annex = [["BORSA İSTANBUL A.Ş. [TEST] 20.02.2014 10:00:00"], ["Finansal Durum Tablosu (Bilanço)"], [None], ["ekte yer almaktadır.<br/>"]]
    rows = [*annex, *annex, [title], ["Bilanço"], HEAD, ["Dönem", "31.12.2013", "31.12.2012"], UNIT, ["TOPLAM VARLIKLAR", 900, 800]]
    if second:
        rows.append([title if second == "same" else second])
    d = legacy.parse_bytes(xlsx_bytes(rows), "MT_TEST.xls")
    out = items.from_legacy(d)
    if code:
        assert out.iloc[0][["code", "year", "quarter", "total_assets"]].tolist() == [code, 2013, 4, 900]
        assert out.iloc[0].published == "20.02.2014 10:00:00"
    else:
        assert out.empty
