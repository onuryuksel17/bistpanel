"""Calendar-boundary tests for monthly total returns."""

import math

import numpy as np
import pandas as pd
import pytest

from bistpanel import actions


def _daily(dates, prices):
    raw = pd.DataFrame({"date": pd.to_datetime(dates), "close": prices})
    balances = pd.DataFrame(columns=["year", "quarter", "paid_in_capital"])
    daily, _ = actions.adjust_firm(raw, balances)
    return daily


def _summarize(dates, prices):
    # Use the public daily-to-monthly chain, not a replica of the aggregation.
    return actions.monthly(_daily(dates, prices))


def _returns_missing(row):
    assert pd.isna(row.ret) and pd.isna(row.logret_sq_sum)


def test_first_close_is_observed_but_first_return_is_missing():
    m = _summarize(["2024-01-31"], [100.0])
    assert list(m) == ["ym", "n_days", "ret", "logret_sq_sum", "adj_close", "close", "shares", "mcap", "last_date"]
    row = m.iloc[0]
    assert row.ym == 202401 and row.n_days == 0
    _returns_missing(row)
    assert row.close == 100 and row.adj_close == 100
    assert row.last_date == pd.Timestamp("2024-01-31")


def test_observed_flat_return_is_not_missing_and_absent_month_is_not_created():
    m = _summarize(["2023-12-29", "2024-01-30", "2024-01-31", "2024-03-01"], [100.0] * 4)
    assert list(m.ym) == [202312, 202401, 202403]
    assert list(m.n_days) == [0, 2, 0]
    assert m.iloc[1].ret == m.iloc[1].logret_sq_sum == 0.0
    _returns_missing(m.iloc[2])
    assert m.iloc[2].last_date == pd.Timestamp("2024-03-01")


def test_inception_month_is_partial_even_with_valid_daily_returns():
    m = _summarize(["2024-01-02", "2024-01-03", "2024-01-04"], [100.0, 110.0, 99.0])
    row = m.iloc[0]
    assert row.n_days == 2
    _returns_missing(row)
    assert row.close == pytest.approx(99.0)
    assert row.adj_close == pytest.approx(99.0)


def test_long_halt_does_not_assign_multi_month_return_to_resumption_month():
    m = _summarize(
        ["2024-01-31", "2024-03-01", "2024-03-29", "2024-04-01", "2024-04-30"],
        [100.0, 150.0, 165.0, 181.5, 199.65],
    ).set_index("ym")
    assert m.index.tolist() == [202401, 202403, 202404]
    # Old behavior compounded Jan->Mar with Mar->Mar as March +65%; even the observed +10%
    # within March is not a complete calendar-month return. The April anchor is March 29.
    assert m.loc[202403, "n_days"] == 1
    _returns_missing(m.loc[202403])
    assert m.loc[202403, "close"] == 165.0
    assert m.loc[202404, "n_days"] == 2
    assert m.loc[202404, "ret"] == pytest.approx(0.21)
    assert m.loc[202404, "logret_sq_sum"] == pytest.approx(2 * math.log(1.1)**2)


def test_multiday_suspension_within_anchored_month_does_not_erase_return():
    m = _summarize(["2023-12-29", "2024-01-02", "2024-01-31"], [100.0, 110.0, 99.0])
    row = m.iloc[1]
    assert row.n_days == 2
    assert row.ret == pytest.approx(-0.01)
    assert row.logret_sq_sum == pytest.approx(math.log(1.1)**2 + math.log(0.9)**2)


def test_all_missing_with_multiple_rows_is_not_summed_to_zero():
    raw = pd.DataFrame({"date": pd.to_datetime(["2024-01-30", "2024-01-31"]),
                        "logret": [np.nan, np.nan], "adj_close": [100.0, 100.0],
                        "close": [100.0, 100.0], "shares": [10.0, 10.0], "mcap": [1000.0, 1000.0]})
    row = actions.monthly(raw).iloc[0]
    assert row.n_days == 0
    _returns_missing(row)
    assert row.close == 100.0 and row.shares == 10.0 and row.mcap == 1000.0


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_unresolved_or_invalid_return_is_not_omitted_from_monthly_total(bad):
    daily = _daily(["2023-12-29", "2024-01-04", "2024-01-31", "2024-02-29"], [100.0, 110.0, 121.0, 133.1])
    daily.loc[1, "event"] = "unverified capital increase"
    daily.loc[1, "logret"] = bad
    m = actions.monthly(daily).set_index("ym")
    assert m.loc[202401, "n_days"] == 1
    _returns_missing(m.loc[202401])
    assert m.loc[202402, "ret"] == pytest.approx(0.10)


def test_as_of_is_inclusive_does_not_use_future_rows_or_publish_partial_month():
    d = _daily(["2023-12-29", "2024-01-31", "2024-02-15", "2024-02-29", "2024-03-29"], [100.0, 110.0, 121.0, 133.1, 146.41])
    before = actions.monthly(d, as_of="2024-02-15").set_index("ym")
    assert before.index.tolist() == [202312, 202401, 202402]
    assert before.loc[202401, "ret"] == pytest.approx(0.10)
    assert before.loc[202402, "last_date"] == pd.Timestamp("2024-02-15")
    assert before.loc[202402, "n_days"] == 1
    _returns_missing(before.loc[202402])
    pd.testing.assert_frame_equal(before, actions.monthly(d.iloc[:3], as_of="2024-02-15").set_index("ym"))
    finished = actions.monthly(d, as_of="2024-02-29").set_index("ym")
    assert finished.loc[202402, "ret"] == pytest.approx(0.21)
    assert finished.loc[202402, "n_days"] == 2


def test_as_of_on_last_weekday_before_a_weekend_month_end_keeps_the_month():
    # 29 March 2024 is a Friday; 30-31 March are a weekend.
    d = _daily(["2024-02-29", "2024-03-27", "2024-03-29"], [100.0, 105.0, 110.0])
    assert actions.monthly(d, as_of="2024-03-29").set_index("ym").loc[202403, "ret"] == pytest.approx(0.10)
    assert pd.isna(actions.monthly(d, as_of="2024-03-28").set_index("ym").loc[202403, "ret"])
    for weekend_cutoff in ("2024-03-30", "2024-03-31"):
        assert actions.monthly(d, as_of=weekend_cutoff).set_index("ym").loc[202403, "ret"] == pytest.approx(0.10)
    leap = _daily(["2020-01-31", "2020-02-28"], [100.0, 90.0])  # 29 February 2020 is a Saturday
    assert actions.monthly(leap, as_of="2020-02-29").set_index("ym").loc[202002, "ret"] == pytest.approx(-0.10)


def test_monthly_orders_actual_days_and_rejects_duplicate_or_missing_dates():
    d = _daily(["2023-12-29", "2024-01-03", "2024-01-31"], [100.0, 110.0, 121.0])
    pd.testing.assert_frame_equal(actions.monthly(d), actions.monthly(d.iloc[::-1]))
    with pytest.raises(ValueError, match="duplicate.*trading day"):
        actions.monthly(pd.concat([d, d.iloc[[-1]]]))
    with pytest.raises(ValueError, match="missing.*date"):
        actions.monthly(d.assign(date=pd.NaT))


def test_january_to_june_and_later_june_quote_neither_make_a_june_return():
    # January->June was +5%, June->June +10%; neither +15.5% nor +10%
    # is a known full June return without a May anchor.
    d = _daily(["2024-01-31", "2024-06-03", "2024-06-28", "2024-07-31"], [40.0, 42.0, 46.2, 46.2])
    assert d.ret.iloc[1:3].tolist() == pytest.approx([0.05, 0.10])
    m = actions.monthly(d).set_index("ym")
    assert m.index.tolist() == [202401, 202406, 202407]
    assert m.loc[202406, "n_days"] == 1
    _returns_missing(m.loc[202406])
    assert m.loc[202407, "ret"] == 0.0


def _terminal_cash(trade, settlement, cash):
    # The verified-events layer returns this shape: the payment is not a price.
    d = _daily(["2023-12-29", trade], [40.0, 40.0])
    with np.errstate(divide="ignore"):
        logret = np.log(cash / 40.0)
    d.loc[2] = {
        "date": pd.Timestamp(settlement), "close": np.nan, "ret": cash / 40.0 - 1,
        "event": "terminal cash confirmed: synthetic", "logret": logret,
        "adj_close": cash, "shares": np.nan, "mcap": np.nan,
    }
    return d


def test_verified_terminal_after_a_long_halt_keeps_daily_settlement_but_not_monthly_return():
    d = _terminal_cash("2024-01-31", "2024-06-28", 46.2)
    original = d.copy()
    m = actions.monthly(d).set_index("ym")
    assert m.index.tolist() == [202312, 202401, 202406]
    row = m.loc[202406]
    assert row.n_days == 0 and row.last_date == pd.Timestamp("2024-06-28")
    assert row.adj_close == 46.2 and pd.isna(row.close) and pd.isna(row.mcap)
    _returns_missing(row)
    assert d.ret.iloc[-1] == pytest.approx(0.155)
    assert d.event.iloc[-1].startswith("terminal cash confirmed")
    pd.testing.assert_frame_equal(d, original)


@pytest.mark.parametrize("cash, expected", [(0.0, -1.0), (20.0, -0.50)])
def test_anchored_terminal_settlement_has_return_but_does_not_carry_stale_quote(cash, expected):
    d = _terminal_cash("2024-01-10", "2024-01-31", cash)
    row = actions.monthly(d).set_index("ym").loc[202401]
    assert row.ret == pytest.approx(expected)
    assert row.n_days == 2 and row.adj_close == cash
    assert pd.isna(row.close) and pd.isna(row.shares) and pd.isna(row.mcap)
    if cash == 0:
        assert pd.isna(row.logret_sq_sum)
    else:
        assert row.logret_sq_sum == pytest.approx(math.log(0.5)**2)


def test_no_price_padding_cannot_fabricate_prior_month_anchor():
    d = _daily(["2024-01-31", "2024-03-29"], [40.0, 44.0])
    d.loc[2] = {"date": pd.Timestamp("2024-02-29"), "close": np.nan, "event": ""}
    with pytest.raises(ValueError, match="padded price"):
        actions.monthly(d)
