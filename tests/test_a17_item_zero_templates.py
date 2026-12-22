"""K36: row order and a note number are never evidence of a monetary observation."""
import warnings

import numpy as np
import pandas as pd
import pytest

from bistpanel.kap import items


def _long(label, pairs, section="income", **extra):
    return pd.DataFrame({"section": section, "row": range(len(pairs)), "label": label,
                         "current": [p[0] for p in pairs], "previous": [p[1] for p in pairs], **extra})


def _pair(d, metric):
    return [items.extract(d, field)[metric] for field in ("current", "previous")]


@pytest.mark.parametrize("label,metric,section", [
    ("BRÜT KAR (ZARAR)", "ytd_gross_profit", "income"), ("DÖNEM KARI (ZARARI)", "ytd_net_income", "income"),
    ("TOPLAM VARLIKLAR", "total_assets", "balance"), ("Hasılat", "ytd_revenue", "income"),
    ("Brüt Kâr (Zarar)", "ytd_gross_profit", "comprehensive"), ("Dönem Net Kârı", "ytd_net_income", "income"),
])
@pytest.mark.parametrize("reverse", [False, True])
def test_only_a_whole_zero_template_yields_to_a_reported_row(label, metric, section, reverse):
    rows = [(0., 0.), (42., 32.)]
    if reverse:
        rows.reverse()
    d = _long(label, rows, section, note=[18, 15], unit=[1, 1])
    assert _pair(d, metric) == [42., 32.]


@pytest.mark.parametrize("label,metric", [("BRÜT KAR (ZARAR)", "ytd_gross_profit"), ("DÖNEM KARI (ZARARI)", "ytd_net_income")])
@pytest.mark.parametrize("pairs,expected", [
    ([(0., 5.), (42., 32.)], [None, None]), ([(42., 32.), (0., 5.)], [None, None]), ([(0., 5.), (42., 5.)], [None, 5.]),
    ([(42., 32.), (42., 30.)], [42., None]), ([(0., None), (42., 32.)], [None, 32.]), ([(None, 0.), (42., 32.)], [42., None]),
])
def test_a_conflict_is_judged_in_the_column_being_read(label, metric, pairs, expected):
    # A22/K45: a disagreement or a blank in the comparative column says nothing about the current one.
    with pytest.warns(UserWarning, match="conflicting.*candidate"):
        found = _pair(_long(label, pairs), metric)
    assert [None if pd.isna(v) else v for v in found] == expected


@pytest.mark.parametrize("pairs,expected", [([(0., 0.)], [0., 0.]), ([(0., 5.)], [0., 5.]),
                                          ([(42., 32.), (42., 32.)], [42., 32.])])
def test_genuine_standalone_zero_or_identical_nonzero_rows_remain_observable(pairs, expected):
    assert _pair(_long("DÖNEM KARI", pairs), "ytd_net_income") == expected


def test_multiple_all_zero_placeholders_do_not_create_evidence():
    assert all(pd.isna(_pair(_long("DÖNEM KARI", [(0., 0.), (0., 0.)]), "ytd_net_income")))


@pytest.mark.parametrize("extra", [{"current_3m": [9., 7.], "previous_3m": [0., 7.]},
                                   {"current_3m": [0., 7.], "previous_3m": [None, 7.]}])
def test_every_physical_quarter_amount_can_disprove_the_empty_template(extra):
    d = _long("BRÜT KAR (ZARAR)", [(0., 0.), (42., 32.)], **extra)
    with pytest.warns(UserWarning, match="conflicting.*candidate"):
        assert all(pd.isna(_pair(d, "ytd_gross_profit")))


def test_optional_quarter_not_in_layout_does_not_invalidate_all_zero_ytd_template():
    d = _long("BRÜT KAR (ZARAR)", [(0., 0.), (42., 32.)], current_3m=[np.nan, np.nan], previous_3m=[np.nan, np.nan])
    assert _pair(d, "ytd_gross_profit") == [42., 32.]


def test_equal_zero_template_cannot_cancel_distinct_nonzero_rows():
    d = _long("DÖNEM KARI", [(0., 0.), (42., 32.), (8., 7.)])
    with pytest.warns(UserWarning, match="conflicting.*candidate"):
        assert all(pd.isna(_pair(d, "ytd_net_income")))


def test_allocation_caption_is_not_a_net_total_and_cannot_set_it():
    d = _long(["DÖNEM KARININ DAĞILIMI", "DÖNEM KARI (ZARARI)"], [(0., 5.), (42., 32.)])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert _pair(d, "ytd_net_income") == [42., 32.]


def test_gross_subtotal_cannot_override_conflict_between_overall_totals():
    d = _long(["BRÜT KAR (ZARAR)", "BRÜT KAR (ZARAR)", "Ticari Faaliyetlerden Brüt Kar"], [(0., 5.), (42., 32.), (900., 800.)])
    with pytest.warns(UserWarning, match="conflicting.*candidate"):
        assert all(pd.isna(_pair(d, "ytd_gross_profit")))


@pytest.mark.parametrize("metric,label,section", [
    ("ytd_operating_profit", "Esas Faaliyet Kârı", "income"), ("ytd_cfo", "İşletme Faaliyetlerinden Nakit Akışları", "cashflow"),
])
def test_unit_verified_special_totals_allow_only_proven_whole_zero_templates(metric, label, section):
    d = _long(label, [(0., 0.), (42., 32.)], section, current_tl_status=["ok", "ok"], previous_tl_status=["ok", "ok"],
              verified_current_tl=[0., 42.], verified_previous_tl=[0., 32.])
    assert _pair(d, metric) == [42., 32.]
    d.loc[0, ["current_tl_status", "verified_current_tl"]] = ["unparseable", np.nan]
    with pytest.warns(UserWarning, match="unparseable"):
        assert pd.isna(items.extract(d)[metric])


@pytest.mark.parametrize("conflict", [False, True])
def test_revenue_helpers_agree_on_the_whole_filing_candidate(conflict):
    previous = 9. if conflict else 0.
    d = _long("Hasılat", [(0., previous), (42., 32.)], current_3m=[0., 14.], previous_3m=[0., 12.],
              codes="FICT", quarter=2, year=2095, notification_id=888, statement_type="Solo", unit=1,
              current_3m_start="2095-04-01", current_3m_end="2095-06-30")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        basic = items.reported_revenue(d).iloc[0]
        standard = items.from_html(d).iloc[0]
    if conflict:
        assert pd.isna(basic.ytd_revenue) and pd.isna(standard.ytd_revenue)
        assert basic.method == standard.reported_revenue_method == "conflict"
    else:
        assert basic.ytd_revenue == standard.ytd_revenue == 42.
        assert basic.q_revenue == standard.reported_q_revenue == 14.


def test_template_period_net_cannot_obscure_valid_zero_parent_attribution():
    d = _long(["DÖNEM KARI", "DÖNEM KARI", "Dönem Kârının Dağılımı", "Ana Ortaklık Payları", "Azınlık Payları",
               "Toplam Kapsamlı Gelirin Dağılımı", "Ana Ortaklık Payları", "Azınlık Payları"],
              [(0., 0.), (42., 32.), (None, None), (0., 0.), (42., 32.), (None, None), (0., 0.), (40., 30.)])
    d = pd.concat([d, _long("Azınlık Payları", [(500., 450.)], "balance").assign(row=90)], ignore_index=True)
    assert _pair(d, "ytd_net_income_parent") == [0., 0.]
