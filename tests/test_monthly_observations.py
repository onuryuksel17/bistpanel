"""Regression tests for distinguishing no observed return from a flat month."""

import math

import numpy as np
import pandas as pd
import pytest

from bistpanel import actions


def _summarize(dates, prices):
    """Use the public daily-to-monthly chain, not a replica of the aggregation."""
    raw = pd.DataFrame({"date": pd.to_datetime(dates), "close": prices})
    balances = pd.DataFrame(columns=["year", "quarter", "paid_in_capital"])
    daily, _ = actions.adjust_firm(raw, balances)
    return actions.monthly(daily)


def test_first_close_is_observed_but_first_return_is_missing():
    m = _summarize(["2024-01-31"], [100.0])
    assert list(m) == ["ym", "n_days", "ret", "logret_sq_sum", "adj_close", "close", "shares", "mcap", "last_date"]
    row = m.iloc[0]
    assert row.ym == 202401 and row.n_days == 0
    assert pd.isna(row.ret) and pd.isna(row.logret_sq_sum)
    assert row.close == 100 and row.adj_close == 100
    assert row.last_date == pd.Timestamp("2024-01-31")


def test_observed_flat_return_is_not_missing_and_absent_month_is_not_created():
    m = _summarize(["2024-01-30", "2024-01-31", "2024-03-01"], [100.0, 100.0, 100.0])
    assert list(m.ym) == [202401, 202403]
    assert list(m.n_days) == [1, 1]
    assert list(m.ret) == [0.0, 0.0]
    assert list(m.logret_sq_sum) == [0.0, 0.0]


def test_partial_observations_compound_without_filling_missing_returns():
    m = _summarize(["2024-01-02", "2024-01-03", "2024-01-04"], [100.0, 110.0, 99.0])
    row = m.iloc[0]
    # First close has no prior price; subsequent ratios are 110/100 and 99/110.
    assert row.n_days == 2
    assert row.ret == pytest.approx(-0.01)
    assert row.logret_sq_sum == pytest.approx(math.log(1.1)**2 + math.log(0.9)**2)


def test_all_missing_with_multiple_rows_is_not_summed_to_zero():
    raw = pd.DataFrame({"date": pd.to_datetime(["2024-01-30", "2024-01-31"]),
                        "logret": [np.nan, np.nan], "adj_close": [100., 100.],
                        "close": [100., 100.], "shares": [10., 10.], "mcap": [1000., 1000.]})
    row = actions.monthly(raw).iloc[0]
    assert row.n_days == 0 and pd.isna(row.ret) and pd.isna(row.logret_sq_sum)
    assert row.close == 100. and row.shares == 10. and row.mcap == 1000.
