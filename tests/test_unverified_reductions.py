"""A fall in paid-in capital alone is not the shareholder's return."""
import math

import pandas as pd
import pytest

from bistpanel import actions


def _flat_quotes(reduced_capital=80.0):
    prices = pd.DataFrame({"date": pd.to_datetime(["2019-02-11", "2019-02-12"]), "close": [10.0, 10.0]})
    balances = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100.0, reduced_capital]})
    return prices, balances


def test_lower_paid_in_capital_does_not_identify_an_owner_loss():
    prices, balances = _flat_quotes()
    daily, events = actions.adjust_firm(prices, balances, "TEST")
    # A cancellation of held treasury stock can leave an outside owner's
    # share count and quote unchanged. The same ledger/quote observations
    # do not prove that cancellation (or that the owner had a cash payout).
    assert daily.close.tolist() == [10.0, 10.0]
    assert daily.ratio.iloc[-1] == pytest.approx(1.0)
    assert daily.ret.isna().all()
    assert daily.adj_close.isna().all()
    assert daily.event.str.contains("unverified capital reduction", regex=False).all()
    assert len(events) == 1
    label, date, ratio, raw_ratio, note = events[0]
    assert (label, date, ratio) == ("TEST", "2019-03-31", 0.8)
    assert math.isnan(raw_ratio) and "verified reductions are not supported" in note


@pytest.mark.parametrize("legacy", [
    {"unverified_increases": "infer"},
    {"unverified_reductions": "infer"},
])
def test_legacy_capital_reduction_estimate_is_explicit_and_warns(legacy):
    prices, balances = _flat_quotes()
    with pytest.warns(UserWarning, match="Unverified capital reductions"):
        daily, events = actions.adjust_firm(prices, balances, **legacy)
    assert daily.ret.iloc[-1] == pytest.approx(-0.2)  # legacy g * R - 1, not the true owner return
    assert "inferred" in events[0][-1]


def test_reductions_can_stay_missing_with_legacy_increases():
    prices, balances = _flat_quotes()
    daily, _ = actions.adjust_firm(prices, balances, unverified_increases="infer", unverified_reductions="missing")
    assert pd.isna(daily.ret.iloc[-1])


def test_small_reduction_below_materiality_threshold_does_not_mask_flat_quote():
    prices, balances = _flat_quotes(99.5)
    daily, events = actions.adjust_firm(prices, balances)
    assert daily.ret.iloc[-1] == pytest.approx(0.0)
    assert not events


def test_reductions_cannot_be_smuggled_into_verified_increase_api():
    prices, balances = _flat_quotes()
    with pytest.raises(ValueError, match="expected a capital increase"):
        actions.adjust_firm(prices, balances, events={(2019, 1): actions.CapitalEvent("2019-02-12", "bonus")})


def test_invalid_reduction_policy_rejected():
    prices, balances = _flat_quotes()
    with pytest.raises(ValueError, match="unverified_reductions"):
        actions.adjust_firm(prices, balances, unverified_reductions="guess")
