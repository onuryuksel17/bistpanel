"""Cash-flow evidence is not evidence of an ex-date."""

import warnings

import numpy as np
import pandas as pd
import pytest

from bistpanel import actions


def _statements(entries):
    data = pd.DataFrame(entries, columns=["year", "quarter", "ytd_dividends_paid"])
    data["paid_in_capital"] = 100.0
    return data


def _quotes():
    return pd.DataFrame({
        "date": pd.to_datetime(["2024-01-03", "2024-02-02", "2024-03-01", "2024-04-01"]),
        "close": [100.0, 98.0, 93.0, 93.0],
    })


@pytest.mark.parametrize(("entries", "latest"), [
    ([(2024, 1, 0), (2024, 2, 200)], "2024-06-30"),
    ([(2024, 1, 200), (2024, 2, 200), (2024, 3, 150)], "2024-03-31"),
    ([(2024, 1, 0), (2024, 3, 200)], "2024-09-30"),
    ([(2024, 1, None), (2024, 2, ""), (2024, 3, "200")], "2024-09-30"),
    ([(2023, 4, 300), (2024, 1, 200)], "2024-03-31"),
])
def test_positive_ytd_signal_refuses_unverified_date_by_default(entries, latest):
    with pytest.raises(ValueError, match=f"positive dividend cash by {latest}") as error:
        actions.adjust_firm(_quotes(), _statements(entries))
    message = str(error.value)
    assert "ex-dates" in message
    assert "dividends=[DividendEvent(...), ...]" in message
    assert "independently verified" in message
    assert "unverified_dividends='infer'" in message


def test_detected_payment_with_missing_capital_is_not_dropped_before_validation():
    items = _statements([(2024, 1, 200)]).assign(paid_in_capital=np.nan)
    with pytest.raises(ValueError, match="positive dividend cash"):
        actions.adjust_firm(_quotes(), items)


@pytest.mark.parametrize("entries", [
    [(2024, 1, 0), (2024, 2, 0), (2024, 3, -7)],
    [(2024, 1, None), (2024, 2, pd.NA), (2024, 3, "")],
])
def test_blank_or_nonpositive_values_do_not_create_evidence(entries):
    prices = _quotes()
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        for policy in ["raise", "infer"]:
            daily, events = actions.adjust_firm(prices, _statements(entries), unverified_dividends=policy)
            assert not events
            assert daily.ret.iloc[1:].tolist() == pytest.approx([-0.02, 93 / 98 - 1, 0])
    assert not any("Estimating dividends" in str(item.message) for item in captured)


def test_missing_cash_column_leaves_raw_return_unmodified():
    prices = _quotes()
    items = _statements([(2024, 1, None)]).drop(columns="ytd_dividends_paid")
    daily, events = actions.adjust_firm(prices, items)
    assert not events
    assert daily.ret.iloc[1:].tolist() == pytest.approx([-0.02, 93 / 98 - 1, 0])


def test_empty_object_typed_statements_preserve_price_only_mode():
    prices = _quotes()
    items = pd.DataFrame(columns=["year", "quarter", "paid_in_capital", "ytd_dividends_paid"])
    daily, events = actions.adjust_firm(prices, items)
    assert not events
    assert daily.ret.iloc[1:].tolist() == pytest.approx([-0.02, 93 / 98 - 1, 0])


def test_infer_opt_in_warns_and_can_guess_the_wrong_month():
    prices = _quotes()
    items = _statements([(2024, 1, 200), (2024, 2, 200)])
    with pytest.warns(UserWarning, match="dividend ex-dates are unverified"):
        guessed, events = actions.adjust_firm(prices, items, unverified_dividends="infer")
    assert events[0][1] == "2024-03-01"
    assert "inferred; ex-date unverified" in events[0][-1]
    assert guessed.ret.iloc[1:].tolist() == pytest.approx([-0.02, 95 / 98 - 1, 0])


def test_infer_does_not_subtract_ytd_across_missing_fiscal_quarters():
    prices = _quotes().assign(date=pd.to_datetime(["2024-04-02", "2024-04-03", "2024-04-04", "2024-04-05"]))
    # The prior Q1 in the table is from another fiscal year.
    items = _statements([(2023, 1, 50), (2024, 2, 200)])
    with pytest.warns(UserWarning, match="dividend ex-dates are unverified"):
        daily, events = actions.adjust_firm(prices, items, unverified_dividends="infer")
    assert not events
    assert daily.ret.iloc[1:].tolist() == pytest.approx([-0.02, 93 / 98 - 1, 0])


@pytest.mark.parametrize("policy", ["raise", "infer"])
def test_verified_schedule_takes_precedence_over_paid_cash_and_legacy_arguments(policy):
    prices = _quotes()
    items = _statements([(2024, 1, 200), (2024, 2, 500)])
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        daily, events = actions.adjust_firm(
            prices, items, dividends=[actions.DividendEvent("2024-02-02", 2, "fixture:D1")],
            unverified_dividends=policy, unverified_increases="infer", unverified_reductions="infer",
        )
        intentionally_empty, no_events = actions.adjust_firm(prices, items, dividends=[], unverified_dividends=policy)
    assert not any("Estimating dividends" in str(item.message) for item in captured)
    assert len(events) == 1 and events[0][1] == "2024-02-02"
    assert daily.ret.iloc[1:].tolist() == pytest.approx([0, 93 / 98 - 1, 0])
    assert not no_events and intentionally_empty.ret.iloc[1] == pytest.approx(-0.02)


@pytest.mark.parametrize("policy", ["raise", "infer"])
def test_terminal_cash_cannot_bypass_positive_or_uncertain_ordinary_payouts(policy):
    prices = _quotes()
    items = _statements([(2024, 1, 0), (2024, 2, 100)])
    terminal = actions.TerminalCashEvent("2024-04-02", "2024-04-01", 0, "fixture:T1")
    with pytest.raises(ValueError, match="Inference is not available with terminal_cash") as error:
        actions.adjust_firm(prices, items, terminal_cash=terminal, unverified_dividends=policy)
    assert "verified dividends=[DividendEvent(...), ...]" in str(error.value)
    daily, _ = actions.adjust_firm(
        prices, items, dividends=[], terminal_cash=terminal, unverified_dividends=policy,
    )
    assert daily.ret.iloc[-1] == -1
    assert daily.logret.iloc[-1] == -np.inf


@pytest.mark.parametrize("cash", [0, 46.5])
def test_terminal_cash_without_detected_dividend_payment_remains_available(cash):
    prices = _quotes()
    items = _statements([(2024, 1, None), (2024, 2, 0)])
    terminal = actions.TerminalCashEvent("2024-04-02", "2024-04-01", cash, "fixture:T1")
    daily, events = actions.adjust_firm(prices, items, terminal_cash=terminal)
    assert len(events) == 1 and events[0][1] == "2024-04-02"
    assert daily.ret.iloc[-1] == cash / 93 - 1
    assert pd.isna(daily.close.iloc[-1])


def test_invalid_dividend_policy_rejected_explicitly():
    with pytest.raises(ValueError, match="unverified_dividends must be"):
        actions.adjust_firm(_quotes(), _statements([(2024, 1, 0)]), unverified_dividends="silent")


@pytest.mark.parametrize(("year", "quarter"), [(2024, None), (2024, 0), (2024, 1.5), (None, 1), (2024.5, 1)])
def test_undated_positive_cash_cannot_silently_disappear(year, quarter):
    items = _statements([(year, quarter, 200)]).assign(paid_in_capital=np.nan)
    for policy in ("raise", "infer"):
        with pytest.raises(ValueError, match="positive reported dividend cash requires a valid year and quarter"):
            actions.adjust_firm(_quotes(), items, unverified_dividends=policy)


def test_positive_cash_needs_finite_amount_and_period_columns():
    with pytest.raises(ValueError, match="positive reported dividend cash must be finite"):
        actions.adjust_firm(_quotes(), _statements([(2024, 1, np.inf)]))
    with pytest.raises(ValueError, match="positive reported dividend cash requires a valid year and quarter"):
        actions.adjust_firm(_quotes(), _statements([(2024, 1, 200)]).drop(columns="quarter"))
