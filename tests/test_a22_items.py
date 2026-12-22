"""A22: values that A17's guards removed although nothing in the filing disputed them."""
import warnings

import numpy as np
import pandas as pd
import pytest

from bistpanel.kap import items

PARENT, MINORITY = "Ana Ortaklık Payları", "Azınlık Payları"
BLOCK, OCI = ("Dönem Kârının Dağılımı", None, None), ("Toplam Kapsamlı Gelirin Dağılımı", None, None)
FY = "2012-01-01/2012-12-31"


def rows(values, section="income", start=0):
    d = pd.DataFrame(values, columns=["label", "current", "previous"]).assign(section=section)
    d["row"] = range(start, start + len(d))
    for side in ("current", "previous"):
        d[side] = pd.to_numeric(d[side])
        d[f"verified_{side}_tl"] = d[side]
        d[f"{side}_tl_status"] = np.where(d[side].isna(), "missing", "ok")
    return d


def filing(*parts, evidence="dated", interval=None, **meta):
    d = pd.concat(parts, ignore_index=True)
    d["row"] = range(len(d))
    d["current_flow_interval"] = interval
    if evidence is not None:
        d["filing_period_evidence"] = evidence
    return d.assign(**{**dict(code="FICT", year=2012, quarter=4, period="Yıllık", published="20.02.2013 15:30:00",
                              statement_type="solo", source_file="a.zip::MT_FICT.xls"), **meta})


def pair(d, item):
    return [None if pd.isna(v := items.extract(d, side)[item]) else v for side in ("current", "previous")]


@pytest.mark.parametrize("label,item,section", [
    ("Amortisman", "ytd_depreciation", "cashflow"), ("DÖNEM KARI (ZARARI)", "ytd_net_income", "income"),
    ("TOPLAM VARLIKLAR", "total_assets", "balance"), ("Finansal Giderler (-)", "ytd_fin_expense", "income"),
])
@pytest.mark.parametrize("reverse", [False, True])
def test_blank_second_template_is_not_a_competing_amount(label, item, section, reverse):
    values = [(label, 42., 32.), (label, None, None)]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert pair(rows(values[::-1] if reverse else values, section), item) == [42., 32.]


@pytest.mark.parametrize("status", ["unparseable", "unverified_unit", "unverified_period", "conflict", None])
def test_a_refused_amount_still_competes_with_a_readable_one(status):
    d = rows([("DÖNEM KARI", 42., 32.), ("DÖNEM KARI", None, 32.)])
    d.loc[1, "current_tl_status"] = status
    with pytest.warns(UserWarning, match="ytd_net_income"):
        assert pair(d, "ytd_net_income") == [None, 32.]


@pytest.mark.parametrize("total", [None, 0.])
@pytest.mark.parametrize("finance,expected", [(None, 42.), (0., 42.), (42., 42.), (5., None)])
def test_unfilled_gross_total_yields_to_the_trading_line_only_if_it_is_the_whole(total, finance, expected):
    d = rows([("Ticari Faaliyetlerden Brüt Kar", 42., 32.), ("Finans Sektörü Faaliyetlerinden Brüt Kar", finance, None),
              ("BRÜT KAR/ZARAR", total, 37.)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert pair(d, "ytd_gross_profit") == [expected, 37.]


def test_filled_or_refused_gross_total_is_never_replaced():
    d = rows([("Ticari Faaliyetlerden Brüt Kar", 42., 32.), ("BRÜT KAR/ZARAR", 50., None)])
    assert pair(d, "ytd_gross_profit") == [50., 32.]
    d.loc[1, "previous_tl_status"] = "unparseable"
    assert pair(d, "ytd_gross_profit") == [50., None]


def test_blank_or_zero_trading_line_does_not_invent_a_zero():
    d = rows([("Ticari Faaliyetlerden Brüt Kar", 0., None), ("BRÜT KAR/ZARAR", None, None)])
    assert pair(d, "ytd_gross_profit") == [None, None]


@pytest.mark.parametrize("order", [0, 1])
def test_blank_distribution_template_is_skipped(order):
    full, blank = [BLOCK, (MINORITY, 2., 1.), (PARENT, 40., 31.)], [BLOCK, (MINORITY, None, None), (PARENT, None, None)]
    d = rows([("DÖNEM KARI", 42., 32.), *(full + blank if order else blank + full)])
    assert pair(d, "ytd_net_income_parent") == [40., 31.]


def test_refused_cell_in_a_second_distribution_is_not_a_blank_template():
    d = rows([("DÖNEM KARI", 42., 32.), BLOCK, (PARENT, 40., 31.), BLOCK, (PARENT, None, None)])
    d.loc[4, "current_tl_status"] = "unparseable"
    with pytest.warns(UserWarning, match="ytd_net_income_parent"):
        assert pair(d, "ytd_net_income_parent") == [None, 31.]


@pytest.mark.parametrize("net,expected", [(None, None), (0., 0.), (9., None)])
def test_zero_parent_share_needs_a_reported_zero_result(net, expected):
    d = rows([("DÖNEM KARI", net, None), BLOCK, (MINORITY, 0., None), (PARENT, 0., None)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert pair(d, "ytd_net_income_parent") == [expected, None]


@pytest.mark.parametrize("oci,minority,expected", [
    ([OCI, (MINORITY, 95., None), (PARENT, 0., None)], 700., 0.),
    ([OCI, (MINORITY, 95., None), (PARENT, 0., None)], None, None),
    ([OCI, (MINORITY, 95., None), (PARENT, 0., None)], 0., None),
    ([OCI, (MINORITY, 0., None), (PARENT, 95., None)], 700., None),
    ([OCI, (MINORITY, -95., None), (PARENT, 0., None)], 700., None),
    ([OCI, (MINORITY, 95., None), (PARENT, 3., None)], 700., None),
    ([], 700., None),
])
def test_result_booked_wholly_to_minorities_needs_oci_and_balance_sheet_support(oci, minority, expected):
    d = pd.concat([rows([("DÖNEM KARI", 100., None), BLOCK, (MINORITY, 100., None), (PARENT, 0., None), *oci]),
                   rows([("ÖZKAYNAKLAR", 9000., None), (MINORITY, minority, None)], "balance", 50)], ignore_index=True)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert pair(d, "ytd_net_income_parent")[0] == expected
    assert bool([w for w in caught if "ytd_net_income_parent" in str(w.message)]) == (expected is None)


SUB = "Esas Faaliyetlerden Kaynaklanan Net Nakit"
TAX, INTEREST = ("Vergi Ödemeleri (-)", -9., -4.), ("Ödenen Faiz", -3., -2.)
INVEST = [("B) YATIRIM FAALİYETLERİNDEN KAYNAKLANAN NAKİT AKIMI", None, None), ("Alınan Faiz", 5., 6.),
          ("Yatırım Faaliyetlerinde Kullanılan Nakit", 5., 6.)]


def cash(values, **kw):
    return filing(rows(values, "cashflow"), **{"quarter": 2, "period": "6 Aylık", **kw})


@pytest.mark.parametrize("final", ["İşletme Faaliyetlerinden Elde Edilen Nakit", "İşletme faaliyetlerden sağlanan net nakit",
                                   "İşletme faaliyetlerinde kullanılan net nakit", "İşletme Faalyetlerinden Elde Edilen Nakit",
                                   "Esas Faaliyetlerden Kaynaklanan Net Nakit"])
def test_operating_subtotal_before_interest_and_tax_is_not_the_total(final):
    d = cash([("Net dönem karı", 60., 50.), (SUB, 100., 80.), TAX, ("Kıdem Tazminatı Ödemeleri", None, None), INTEREST, (final, 88., 74.), *INVEST])
    assert pair(d, "ytd_cfo") == [88., 74.]


@pytest.mark.parametrize("sub", ["İşletme Faaliyetlerinden Kaynaklanan Net Nakit", "İşletme Faaliyetlerinden Sağlanan Net Nakit"])
@pytest.mark.parametrize("scale", [1., 1000.])
def test_subtotal_under_the_historical_label_is_questioned_too(sub, scale):
    rows_ = [(sub, 5., 80.), TAX, INTEREST, ("İşletme Faaliyetlerinden Elde Edilen Nakit", -7., 74.), *INVEST]
    d = cash([(a, None if b is None else b * scale, None if c is None else c * scale) for a, b, c in rows_])
    assert pair(d, "ytd_cfo") == [-7. * scale, 74. * scale]


@pytest.mark.parametrize("final", [
    "İşletme Faaliyetlerinden Elde Edilen Nakit Girişi/(Çıkışı)", "İşletme Faaliyetlerinden Net Nakit / (Kullanılan)",
    "İşletme Faaliyetlerinden Nakit Toplamı", "İşletme Faaliyetlerinden Elde Edilen Nakit 5", "- İşletme Faaliyetlerinden Elde Edilen Nakit",
    "I. İşletme Faaliyetlerinden Elde Edilen Nakit", "TOPLAM İŞLETME FAALİYETLERİNDEN NAKİT", "Faaliyetlerden Elde Edilen Net Nakit",
])
def test_a_bridged_total_counts_whatever_its_spelling(final):
    assert pair(cash([(SUB, 100., 80.), TAX, INTEREST, (final, 88., 74.), *INVEST]), "ytd_cfo") == [88., 74.]


def test_a_payment_naming_another_activity_does_not_end_the_operating_block():
    d = cash([(SUB, 100., 80.), ("Yatırım Faaliyetleri ile ilgili ödenen vergi", -9., -4.), ("Finansman Faaliyetlerine İlişkin Ödenen Faiz", -3., -2.),
              ("İşletme Faaliyetlerinden Elde Edilen Nakit", 88., 74.), *INVEST])
    assert pair(d, "ytd_cfo") == [88., 74.]


@pytest.mark.parametrize("final", ["refused", "blank"])
def test_a_final_total_without_a_usable_current_amount_withholds_the_subtotal(final):
    d = cash([(SUB, 100., 80.), TAX, INTEREST, ("İşletme Faaliyetlerinden Elde Edilen Nakit", None, 74.), *INVEST])
    if final == "refused":
        d.loc[3, "current_tl_status"] = "unparseable"
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):
        assert pair(d, "ytd_cfo") == [None, 74.]


FINAL = "İşletme Faaliyetlerinden Elde Edilen Nakit"


@pytest.mark.parametrize("top", [FINAL, "İşletme Faaliyetlerinden Kaynaklanan Net Nakit", "A. İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI"])
@pytest.mark.parametrize("sub", [SUB, "Faaliyetlerden Elde Edilen Nakit Akışları"])
def test_total_printed_above_its_components_is_confirmed_by_them(top, sub):
    if top == FINAL and sub != SUB:
        return  # neither label alone earns a value
    d = cash([(top, 88., 74.), ("Dönem Karı", 50., 40.), ("Düzeltmeler", 50., 40.), (sub, 100., 80.), TAX, INTEREST, *INVEST])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert pair(d, "ytd_cfo") == [88., 74.]


@pytest.mark.parametrize("top", [FINAL, "A. İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI"])
@pytest.mark.parametrize("state", ["missing", "unparseable"])
def test_top_total_without_a_usable_current_amount_withholds_the_subtotal(top, state):
    d = cash([(top, None, 74.), (SUB, 100., 80.), TAX, INTEREST, *INVEST])
    d.loc[0, "current_tl_status"] = state
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):
        assert pair(d, "ytd_cfo") == [None, 74.]


@pytest.mark.parametrize("row", [
    ("Finansman Faaliyetlerine İlişkin Ödenen Faiz", None, None), ("Finansman Faaliyetlerine İlişkin Nakit Faiz Ödemeleri", 0., 0.),
])
def test_only_a_real_heading_ends_the_operating_block(row):
    assert pair(cash([(SUB, 100., 80.), row, TAX, INTEREST, (FINAL, 88., 74.), *INVEST]), "ytd_cfo") == [88., 74.]


@pytest.mark.parametrize("final", ["İşletme Faaliyetlerinden Net Nakit Girişleri", "İşletme Faaliyetlerinden Net Nakit Değişimi",
                                   "İşletme Faaliyetlerinden Nakit Artışı / (Azalışı)", "A- " + FINAL, "(A) " + FINAL, "Net " + FINAL])
def test_an_exact_bridge_outranks_the_wording(final):
    assert pair(cash([(SUB, 100., 80.), TAX, INTEREST, (final, 88., 74.), *INVEST]), "ytd_cfo") == [88., 74.]


@pytest.mark.parametrize("name", ["MT_FICT (1).xls", "MT_FICT_2011.xls", "MT_OTHER.xls", "other.xls"])
def test_the_file_name_never_hides_a_second_operating_total(name):
    d = cash([("İşletme Faaliyetlerinden Kaynaklanan Net Nakit", 100., 80.), TAX, INTEREST, (FINAL, 88., 74.), *INVEST], source_file="a.zip::" + name)
    assert pair(d, "ytd_cfo") == [88., 74.]


@pytest.mark.parametrize("step", ["Esas Faaliyetler Sonucu Oluşan Nakit", "11. Esas Faaliyet ile İlgili Olarak Oluşan Nakit (+)"])
def test_the_working_capital_step_before_the_total_is_no_rival(step):
    d = cash([("Net Dönem Karı", 60., 50.), (step, 120., 90.), ("Diğer", 3., 2.), (SUB, 100., 80.), *INVEST])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert pair(d, "ytd_cfo") == [100., 80.]


def test_a_heading_below_other_amounts_is_an_ordinary_total():
    d = cash([("Net Dönem Karı", 60., 50.), ("Amortisman", 40., 30.), ("İşletme Faaliyetlerinden Nakit Akışları", 100., 80.),
              ("Ödenen Faiz", 10., -4.), ("Ödenen Vergi", 2., -2.), (FINAL, 88., 74.), *INVEST])
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):  # payments printed without their sign
        assert pair(d, "ytd_cfo") == [None, 74.]


def test_direct_method_receipts_and_payments_are_no_rival_totals():
    d = cash([("İşletme Faaliyetlerinden Nakit Girişleri", 500., 400.), ("İşletme Faaliyetlerinden Nakit Çıkışları", -300., -250.),
              ("İşletme Faaliyetlerinden Kaynaklanan Net Nakit", 200., 150.), *INVEST])
    assert pair(d, "ytd_cfo") == [200., 150.]


def test_a_zero_total_on_top_is_not_a_starting_point():
    d = cash([(FINAL, 0., 74.), ("Dönem Karı", 60., 50.), ("Düzeltmeler", 40., 30.), (SUB, 100., 80.), TAX, INTEREST, *INVEST])
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):
        assert pair(d, "ytd_cfo") == [None, 74.]


def test_unfilled_rows_are_neither_totals_nor_headings():
    heading, final = "A. İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI", "İşletme Faaliyetlerinden Elde Edilen Nakit"
    assert pair(cash([(SUB, 100., 80.), (final, 0., 0.), *INVEST]), "ytd_cfo") == [100., 80.]
    assert pair(cash([(heading, 0., 0.), (SUB, 100., 80.), TAX, INTEREST, (final, 88., 74.), *INVEST]), "ytd_cfo") == [88., 74.]


def test_a_heading_that_repeats_the_subtotal_is_a_contradiction():
    d = cash([("A. İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI", 100., 74.), (SUB, 100., 80.), TAX, INTEREST,
              ("İşletme Faaliyetlerinden Elde Edilen Nakit", 88., 74.), *INVEST])
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):
        assert pair(d, "ytd_cfo") == [None, 74.]


def test_operating_totals_that_do_not_bridge_are_ambiguous():
    d = cash([(SUB, 100., 80.), TAX, INTEREST, ("İşletme Faaliyetlerinden Elde Edilen Nakit", 70., 74.), *INVEST])
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):
        assert pair(d, "ytd_cfo") == [None, 74.]


def test_refused_bridge_line_leaves_the_total_unproven():
    d = cash([(SUB, 100., 80.), TAX, INTEREST, ("İşletme Faaliyetlerinden Elde Edilen Nakit", 88., 74.), *INVEST])
    d.loc[1, ["current", "verified_current_tl", "current_tl_status"]] = [np.nan, np.nan, "unparseable"]
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):
        assert pair(d, "ytd_cfo") == [None, 74.]


@pytest.mark.parametrize("tail", [
    INVEST,
    [("Maddi varlık satın alımları", -7., -6.), *INVEST],
    [INVEST[0], ("İşletme Faaliyetlerinden Elde Edilen Nakit", 3., 2.)],
    [("Durdurulan Faaliyetlerin İşletme Faaliyetlerinden Nakit", 3., 2.), *INVEST],
])
def test_single_operating_total_is_kept_whatever_its_wording(tail):
    assert pair(cash([("Net dönem karı", 60., 50.), (SUB, 100., 80.), *tail]), "ytd_cfo") == [100., 80.]


def test_a_named_total_disagreeing_with_the_heading_leaves_both_unproven():
    d = cash([("A. İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI", 100., 80.), ("Esas Faaliyetlerden Kaynaklanan Nakit Akışları", 100., 80.),
              TAX, ("İşletme Faaliyetlerinden Elde Edilen Nakit", 40., 30.), *INVEST])
    with pytest.warns(UserWarning, match="ytd_cfo"):
        assert pair(d, "ytd_cfo") == [None, None]


def test_components_below_a_filled_heading_are_not_later_totals():
    d = cash([("A. İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI", 100., 80.), ("İşletme Faaliyetlerinden Kaynaklanan Nakit Girişi Sınıfları", 500., 400.),
              ("İşletme Faaliyetlerinden Kaynaklanan Diğer Nakit Çıkışları", -20., -10.), ("Faaliyetlerden Elde Edilen Nakit Akışları", 112., 86.),
              TAX, INTEREST, *INVEST])
    assert pair(d, "ytd_cfo") == [100., 80.]


@pytest.mark.parametrize("final", ["İşletme Faaliyetlerinden Sağlanan Nakit Girişleri / (Çıkışları)", "İşletme Faaliyetlerinden Oluşan Net Nakit",
                                   "Ödenen Faiz ve Vergiler Sonrası İşletme Faaliyetlerinden Sağlanan Net Nakit"])
def test_a_result_with_a_component_word_still_disputes_the_subtotal(final):
    d = cash([("Net Dönem Karı", 60., 50.), (SUB, 100., 80.), ("Ödenen Faiz", 10., -4.), ("Ödenen Vergi", 2., -2.), (final, 88., 74.), *INVEST])
    with pytest.warns(UserWarning, match="ytd_cfo.*current"):
        assert pair(d, "ytd_cfo") == [None, 74.]


@pytest.mark.parametrize("final", ["İşletme Faaliyetlerinden Nakit Girişleri / (Çıkışları)", "Toplam İşletme Faaliyetlerinden Nakit Çıkışları",
                                   "Vergi Ödemesi Sonrası İşletme Faaliyetlerinden Nakit", "İşletme Faaliyetlerinden Elde Edilen Nakit (Diğer Ödemeler Dahil)"])
def test_a_bridged_line_is_the_total_even_if_worded_like_a_step(final):
    assert pair(cash([("Net Dönem Karı", 60., 50.), (SUB, 100., 80.), TAX, INTEREST, (final, 88., 74.), *INVEST]), "ytd_cfo") == [88., 74.]


def test_a_discontinued_operations_line_moves_the_total():
    d = cash([(SUB, 91., 80.), ("Durdurulan faaliyetlerden nakit", -3., -6.), (FINAL, 88., 74.), *INVEST])
    assert pair(d, "ytd_cfo") == [88., 74.]


INCOME, CFO = [("Hasılat", 150., 120.)], [(SUB, 41., 32.)]


@pytest.mark.parametrize("evidence,interval,label", [("dated", FY, "file_annual"), ("title_only", None, "file_header_only")])
def test_annual_statement_without_dates_inherits_an_uncontradicted_workbook(evidence, interval, label):
    r = items.from_legacy(filing(rows(INCOME), rows(CFO, "cashflow"), evidence=evidence)).iloc[0]
    assert r.ytd_revenue == 150 and r.ytd_cfo == 41 and r.period_evidence == label
    assert [r.fy_income_interval, r.fy_cashflow_interval] == [interval, interval]


@pytest.mark.parametrize("evidence", ["conflict", None, "unknown"])
def test_contradicted_or_unattested_annual_workbook_lends_nothing(evidence):
    d = filing(rows(INCOME), rows(CFO, "cashflow"), evidence=evidence)
    d.loc[0, "current_flow_interval"] = FY
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = items.from_legacy(d).iloc[0]
    assert r.ytd_revenue == 150 and pd.isna(r.ytd_cfo) and r.fy_income_interval == FY
    assert pd.isna(r.fy_cashflow_interval) and pd.isna(r.period_evidence)


def test_mixed_filing_evidence_is_no_evidence():
    d = filing(rows(INCOME), rows(CFO, "cashflow"))
    d.loc[1, "filing_period_evidence"] = "title_only"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = items.from_legacy(d).iloc[0]
    assert pd.isna(r.ytd_revenue) and pd.isna(r.ytd_cfo)


def test_an_unfilled_period_template_blanks_its_own_statement_only():
    d = filing(rows(INCOME), rows(CFO, "cashflow"))
    d.loc[0, ["current", "verified_current_tl", "current_tl_status"]] = [np.nan, np.nan, "unverified_period"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = items.from_legacy(d).iloc[0]
    assert pd.isna(r.ytd_revenue) and r.ytd_cfo == 41


def test_explicit_annual_intervals_need_no_inheritance():
    r = items.from_legacy(filing(rows(INCOME), rows(CFO, "cashflow"), evidence="conflict", interval=FY)).iloc[0]
    assert r.ytd_revenue == 150 and r.ytd_cfo == 41 and pd.isna(r.period_evidence)
