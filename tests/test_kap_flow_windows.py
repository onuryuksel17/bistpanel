"""Synthetic regression tests for legacy flow labels and parent net income."""
import numpy as np
import pandas as pd
import pytest

from bistpanel.kap import items


@pytest.mark.parametrize("spelling", [
    "30/06/2009",
    "30062009",
])
def test_flow_window_accepts_single_end_date_spelling_variants(spelling):
    assert items._flow_window(f"CARI DONEM {spelling}", "CARI", 2009, 2) == (True, None)


@pytest.mark.parametrize("spelling", [
    "01.01.-30.06.2009",
    "01.01-30.06.2009",
    "01.01.2009 / 30.06.2009",
    "1 OCAK 2009 - 30 HAZIRAN 2009",
    "1/1/2009-30/6/2009",
    "01012009-30062009",
])
def test_flow_window_accepts_equivalent_full_ytd_intervals(spelling):
    assert items._flow_window(f"CARI DONEM {spelling}", "CARI", 2009, 2) == (True, "2009-01-01/2009-06-30")


def test_flow_window_accepts_turkish_months_for_previous_period():
    assert items._flow_window("ONCEKI DONEM 1 OCAK 2008 - 30 HAZIRAN 2008", "ONCEKI", 2008, 2) == (
        True, "2008-01-01/2008-06-30",
    )


@pytest.mark.parametrize("spelling", [
    "01.09.2010-30.09.2010",  # same end, wrong start
    "01.01.2015-31.06.2015",  # invalid end
    "01.01.2012-30.09.312",  # malformed year
    "01.07.2009-31.12.2009",  # special fiscal period
    "01.01.2009-30.06.2010",  # wrong end year
    "30.06.2009 EK BILGI",  # trailing text is not date evidence
    "GG.AA.YYYY",  # incomplete evidence needs the legacy title integration
    "2009",
    "30.06.09",
])
def test_flow_window_rejects_contradictory_or_incomplete_periods(spelling):
    year = 2010 if spelling.startswith("01.09.2010") else 2015 if "2015" in spelling else 2012 if "2012" in spelling else 2009
    quarter = 3 if "09" in spelling and not spelling.startswith("01.07") else 4 if "31.12" in spelling else 2
    assert items._flow_window(f"CARI DONEM {spelling}", "CARI", year, quarter) == (False, None)


def _income_lines(income_parent):
    return pd.DataFrame([
        {"section": "income", "row": 1, "label": "DÖNEM KARI (ZARARI)", "current": 50.0},
        {"section": "income", "row": 2, "label": "Dönem Karının Dağılımı", "current": np.nan},
        {"section": "income", "row": 3, "label": "Ana Ortaklık Payları", "current": income_parent},
        {"section": "comprehensive", "row": 4, "label": "Toplam Kapsamlı Gelirin Dağılımı", "current": np.nan},
        {"section": "comprehensive", "row": 5, "label": "Ana Ortaklık Payları", "current": 999.0},
    ])


def test_parent_net_income_never_falls_back_to_comprehensive_income():
    out = items.extract(_income_lines(np.nan))
    assert pd.isna(out["ytd_net_income_parent"])


def test_parent_net_income_still_comes_from_income_statement():
    out = items.extract(_income_lines(45.0))
    assert out["ytd_net_income_parent"] == 45
