"""Independent hand calculations on synthetic quotes, not sourced issuer returns."""

from datetime import date
from math import log

import numpy as np
import pandas as pd
import pytest

from bistpanel import actions


def _prices(days, closes):
    return pd.DataFrame({"date": pd.to_datetime(days), "close": closes})


def _items(capital=(100, 100, 100), dividends=(0, 0, 0)):
    return pd.DataFrame({
        "year": [2018, 2019, 2019],
        "quarter": [4, 1, 2],
        "paid_in_capital": capital,
        "ytd_dividends_paid": dividends,
    })


@pytest.mark.parametrize(("kind", "subscription", "old_close", "new_close", "capital", "expected"), [
    # Two 49 TL shares plus 2 TL cash replace one 100 TL share.
    ("bonus", 0.0, 100.0, 49.0, 200, 0.0),
    # An old 20 TL share becomes 1.5 × 14.4 = 21.60 TL,
    # plus 2 TL cash, less 3 TL paid (0.5 × 6 TL, not nominal value): 3%.
    ("rights", 6.0, 20.0, 14.4, 150, 0.03),
])
def test_verified_same_day_cash_is_composed_exactly_once(kind, subscription, old_close, new_close, capital, expected):
    prices = _prices(
        ["2019-02-08", "2019-02-11", "2019-02-12", "2019-04-02"],
        [old_close, new_close, new_close * 0.9, new_close * 0.9],
    )
    # Positive YTD cash only in the next quarter: it cannot be allocated a second time.
    items = _items(capital=(100, capital, capital), dividends=(0, 0, 200))
    daily, events = actions.adjust_firm(
        prices,
        items,
        "SYNTHETIC",
        events={(2019, 1): actions.CapitalEvent("2019-02-11", kind, subscription)},
        dividends=[actions.DividendEvent(pd.Timestamp("2019-02-11"), 2.0, "fixture:D1")],
    )

    assert daily.date.tolist() == prices.date.tolist()
    assert daily.close.tolist() == prices.close.tolist()
    assert daily.ret.iloc[1:].tolist() == pytest.approx([expected, -0.1, 0.0])
    assert daily.shares.tolist() == [100, capital, capital, capital]
    assert daily.mcap.iloc[1] == pytest.approx(new_close * capital)
    assert daily.adj_close.iloc[1] == pytest.approx(old_close * (1 + expected))
    assert len(events) == 1
    assert events[0][:3] == ("SYNTHETIC", "2019-02-11", capital / 100)
    assert events[0][-1] == daily.event.iloc[1]
    assert f"{kind} R=" in events[0][-1] and "dividend confirmed" in events[0][-1]
    assert "fixture:D1" in events[0][-1]


def test_verified_cash_only_and_explicitly_empty_schedule():
    prices = _prices(["2019-02-08", "2019-02-11", "2019-02-12"], [10.0, 3.0, 3.1])
    items = _items(dividends=(0, 50, 50))
    daily, events = actions.adjust_firm(
        prices, items, dividends=[actions.DividendEvent(date(2019, 2, 11), 7.2, "fixture:BIG-DIV")],
    )
    assert daily.ret.iloc[1] == pytest.approx(0.02)  # Verified cash may exceed the legacy 50% heuristic cutoff.
    assert events[0][2] == pytest.approx(0.72)
    assert daily.event.iloc[2] == ""
    with pytest.warns(UserWarning, match="dividend ex-dates are unverified"):
        legacy, guesses = actions.adjust_firm(prices, items, unverified_dividends="infer")
    no_cash, events = actions.adjust_firm(prices, items, dividends=[])
    assert guesses and legacy.ret.iloc[1] == pytest.approx(-0.65)
    assert not events and no_cash.ret.iloc[1] == pytest.approx(-0.70)



def test_quarter_total_can_guess_the_wrong_month_for_dividend():
    prices = _prices(["2019-02-08", "2019-02-11", "2019-03-11"], [10.0, 8.0, 4.0])
    items = _items(dividends=(0, 200, 200))
    with pytest.warns(UserWarning, match="dividend ex-dates are unverified"):
        estimated, log_entries = actions.adjust_firm(prices, items, unverified_dividends="infer")
    verified, verified_log = actions.adjust_firm(
        prices, items, dividends=[actions.DividendEvent("2019-02-11", 2, "fixture:D1")],
    )
    assert log_entries[0][1] == "2019-03-11"
    assert "inferred; ex-date unverified" in log_entries[0][-1]
    assert estimated.ret.iloc[1:].tolist() == pytest.approx([-0.2, -0.25])
    assert verified_log[0][1] == "2019-02-11"
    assert verified.ret.iloc[1:].tolist() == pytest.approx([0.0, -0.5])


@pytest.mark.parametrize("event", [
    actions.DividendEvent("2019-02-08", 2.0, "first trade has no anchor"),
    actions.DividendEvent("2019-02-10", 2.0, "missing ex-date"),
    actions.DividendEvent("02/11/2019", 2.0, "ambiguous calendar date"),
    actions.DividendEvent(pd.Timestamp("2019-02-11", tz="Europe/Istanbul"), 2.0, "not a date"),
    actions.DividendEvent(pd.NaT, 2.0, "missing date"),
    actions.DividendEvent("2019-02-11", np.inf, "nonfinite"),
    actions.DividendEvent("2019-02-11", 0, "not a cash distribution"),
    actions.DividendEvent("2019-02-11", -1.0, "negative"),
    actions.DividendEvent("2019-02-11", True, "not a cash amount"),
    actions.DividendEvent("2019-02-11", 2.0, " "),
])
def test_invalid_dividend_inputs_fail_closed(event):
    prices = _prices(["2019-02-08", "2019-02-11"], [10.0, 8.0])
    with pytest.raises(ValueError):
        actions.adjust_firm(prices, _items(), dividends=[event])


def test_duplicate_verified_dividend_date_does_not_pay_twice():
    prices = _prices(["2019-02-08", "2019-02-11"], [10.0, 8.0])
    records = [
        actions.DividendEvent("2019-02-11", 2.0, "fixture:D1"),
        actions.DividendEvent("2019-02-11", 2.0, "fixture:D2"),
    ]
    with pytest.raises(ValueError, match="duplicate verified dividend date"):
        actions.adjust_firm(prices, _items(), dividends=records)


@pytest.mark.parametrize("conflicting_day", ["2019-02-08", "2019-02-11"])
def test_conflicting_quotes_raise_before_deduplication(conflicting_day):
    prices = _prices(["2019-02-08", "2019-02-11", conflicting_day], [10.0, 8.0, 9.0])
    event = actions.DividendEvent("2019-02-11", 2.0, "fixture:D1")
    with pytest.raises(ValueError, match="conflicting close"):
        actions.adjust_firm(prices, _items(), dividends=[event])


def test_identical_prices_and_capital_rows_can_be_deduplicated():
    prices = _prices(["2019-02-08", "2019-02-11", "2019-02-11"], [100.0, 49.0, 49.0])
    items = _items(capital=(100, 200, 200))
    items = pd.concat([items, items.iloc[[1]]], ignore_index=True)
    daily, events = actions.adjust_firm(
        prices,
        items,
        events={(2019, 1): actions.CapitalEvent("2019-02-11", "bonus")},
        dividends=[actions.DividendEvent("2019-02-11", 2, "fixture:D1")],
    )
    assert len(daily) == 2 and len(events) == 1
    assert daily.ret.iloc[-1] == pytest.approx(0)


def test_conflicting_capital_versions_are_not_silently_selected():
    prices = _prices(["2019-02-08", "2019-02-11"], [100.0, 49.0])
    items = _items(capital=(100, 200, 200))
    items = pd.concat([items, items.iloc[[1]].assign(paid_in_capital=210)], ignore_index=True)
    with pytest.raises(ValueError, match="conflicting paid_in_capital"):
        actions.adjust_firm(prices, items, events={(2019, 1): actions.CapitalEvent("2019-02-11", "bonus")})


@pytest.mark.parametrize(("cash", "terminal_return", "logret"), [(2.0, -0.8, log(0.2)), (0.0, -1.0, -np.inf)])
def test_explicit_terminal_cash_is_separate_from_last_quote(cash, terminal_return, logret):
    prices = _prices(["2019-01-30", "2019-01-31"], [11.0, 10.0])
    # One TL/share in the cash-flow field is not independent evidence of an ordinary dividend.
    daily, events = actions.adjust_firm(
        prices, _items(dividends=(0, 100, 100)), "SYNTHETIC",
        dividends=[],
        terminal_cash=actions.TerminalCashEvent("2019-02-01", "2019-01-31", cash, "fixture:T1"),
    )
    assert daily.ret.iloc[1] == pytest.approx(10 / 11 - 1)
    assert daily.date.iloc[-1] == pd.Timestamp("2019-02-01")
    assert daily[["close", "ratio", "shares", "mcap"]].iloc[-1].isna().all()
    assert daily.ret.iloc[-1] == pytest.approx(terminal_return)
    assert daily.logret.iloc[-1] == pytest.approx(logret)
    assert daily.adj_close.iloc[-1] == pytest.approx(cash)  # 11 × (10 / 11) × (cash / 10).
    assert len(events) == 1
    assert events[0][:3] == ("SYNTHETIC", "2019-02-01", cash / 10)
    assert np.isnan(events[0][3]) and events[0][-1].startswith("terminal cash confirmed")
    assert "fixture:T1" in events[0][-1]
    month = actions.monthly(daily).set_index("ym")
    assert month.loc[201902, "ret"] == pytest.approx(terminal_return)
    assert pd.isna(month.loc[201902, "close"])


def test_dividend_and_terminal_cash_can_coexist_with_distinct_evidence():
    prices = _prices(["2019-02-07", "2019-02-08", "2019-02-11"], [10.0, 8.0, 8.0])
    daily, events = actions.adjust_firm(
        prices,
        _items(),
        dividends=[actions.DividendEvent("2019-02-08", 2, "fixture:D1")],
        terminal_cash=actions.TerminalCashEvent("2019-02-12", "2019-02-11", 4, "fixture:T1"),
    )
    assert daily.ret.iloc[1:].tolist() == pytest.approx([0, 0, -0.5])
    assert daily.adj_close.iloc[-1] == pytest.approx(5)
    assert "fixture:D1" in events[0][-1]
    assert "fixture:T1" in events[1][-1]


@pytest.mark.parametrize("cash", [-1.0, np.nan, np.inf, True, "2.00"])
def test_unusable_terminal_amount_is_not_a_total_loss(cash):
    prices = _prices(["2019-01-30", "2019-01-31"], [11.0, 10.0])
    with pytest.raises(ValueError, match="terminal cash per share"):
        actions.adjust_firm(
            prices,
            _items(),
            terminal_cash=actions.TerminalCashEvent("2019-02-01", "2019-01-31", cash, "fixture:T1"),
        )


def test_terminal_requires_anchored_trade_and_later_date_not_a_gap():
    prices = _prices(["2019-01-30", "2019-01-31", "2019-04-01"], [11.0, 10.0, 7.0])
    daily, events = actions.adjust_firm(prices, _items())
    assert daily.date.tolist() == prices.date.tolist()
    assert not events  # Even a long price gap provides no evidence of any terminal cash.
    with pytest.raises(ValueError, match="final observed raw close"):
        actions.adjust_firm(
            prices,
            _items(),
            terminal_cash=actions.TerminalCashEvent("2019-02-01", "2019-01-31", 2.0, "fixture:T1"),
        )
    same_day = actions.TerminalCashEvent("2019-04-01", "2019-04-01", 2.0, "fixture:T2")
    with pytest.raises(ValueError, match="must be after the last trade"):
        actions.adjust_firm(prices, _items(), terminal_cash=same_day)
    with pytest.raises(ValueError, match="final observed raw close"):
        actions.adjust_firm(prices.iloc[:0], _items(), terminal_cash=actions.TerminalCashEvent("2019-04-02", "2019-04-01", 2, "fixture:T3"))


def test_cash_options_reject_nonfinite_anchor_prices():
    prices = _prices(["2019-01-30", "2019-01-31"], [11.0, np.inf])
    with pytest.raises(ValueError, match="finite positive raw close"):
        actions.adjust_firm(
            prices,
            _items(),
            terminal_cash=actions.TerminalCashEvent("2019-02-01", "2019-01-31", 2, "fixture:T1"),
        )
