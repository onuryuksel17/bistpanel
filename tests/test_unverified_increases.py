"""An inferred bonus vs rights issue is not identified by the same quotes."""
import math

import pandas as pd
import pytest

from bistpanel import actions


def _inputs(dates=("2019-02-11", "2019-02-12"), closes=(2.0, 1.8), capital=(100.0, 125.0)):
    prices = pd.DataFrame({"date": pd.to_datetime(list(dates)), "close": closes})
    balances = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": capital})
    return prices, balances


def test_unverified_small_rights_or_bonus_is_missing_by_default():
    prices, balances = _inputs()
    daily, event_log = actions.adjust_firm(prices, balances, "TEST")
    assert daily.close.tolist() == [2.0, 1.8]
    assert daily.ratio.iloc[1] == pytest.approx(0.9)
    assert daily[["ret", "logret", "shares", "mcap", "adj_close"]].isna().all().all()
    assert daily.event.str.contains("unverified capital increase", regex=False).all()
    assert len(event_log) == 1
    label, date, factor, raw_ratio, note = event_log[0]
    assert (label, date, factor) == ("TEST", "2019-03-31", 1.25)
    assert math.isnan(raw_ratio) and "2 observed price row(s)" in note
    month = actions.monthly(daily).iloc[0]
    assert month.n_days == 0 and pd.isna(month.ret)


@pytest.mark.parametrize(("kind", "price", "expected"), [("rights", 1.0, 0.0), ("bonus", 0.0, 0.125)])
def test_same_quotes_support_distinct_verified_events(kind, price, expected):
    prices, balances = _inputs()
    terms = {(2019, 1): actions.CapitalEvent("2019-02-12", kind, price)}
    daily, event_log = actions.adjust_firm(prices, balances, events=terms)
    # (1.8*1.25 - 0.25*subscription_price)/2 - 1: 0% for rights, +12.5% for bonus.
    assert daily.ret.iloc[-1] == pytest.approx(expected)
    assert daily.adj_close.iloc[-1] == pytest.approx(2.0 * (1 + expected))
    assert daily.shares.tolist() == [100, 125]
    assert len(event_log) == 1 and "confirmed" in event_log[0][-1]
    assert not daily.event.str.contains("unverified capital increase", regex=False).any()


def test_legacy_price_inference_requires_explicit_opt_in_and_warns():
    prices, balances = _inputs()
    with pytest.warns(UserWarning, match="Unverified capital increases"):
        daily, event_log = actions.adjust_firm(prices, balances, unverified_increases="infer")
    assert daily.ret.iloc[-1] == pytest.approx(0.125)
    assert event_log[0][-1] == "bonus R=1.250 inferred"


def test_cutoff_and_later_daily_returns_do_not_heal_adjusted_close():
    dates = ["2018-12-28", "2018-12-31", "2019-02-12", "2019-06-14", "2019-06-17", "2019-06-18"]
    prices, balances = _inputs(dates, [2.0, 2.0, 1.8, 1.8, 1.98, 1.98])
    daily, event_log = actions.adjust_firm(prices, balances)
    d = daily.set_index("date")
    # The window opens one quarter before the prior quarter end (rights ex-dates can precede
    # registration) and includes the current quarter end + 75 days.
    assert pd.isna(d.loc["2018-12-31", "ret"])
    assert pd.isna(d.loc["2019-06-14", "ret"])
    assert d.loc["2019-06-17", "ret"] == pytest.approx(0.1)
    assert d.loc["2019-06-18", "ret"] == pytest.approx(0)
    assert pd.isna(d.loc["2019-06-18", "adj_close"])
    assert d.loc["2019-06-18", "shares"] == pytest.approx(125.0)
    assert "(2018-09-30, 2019-06-14]" in event_log[0][-1]


def test_price_gap_spanning_entire_window_masks_first_post_gap_link_only():
    dates = ["2018-09-28", "2019-06-17", "2019-06-18"]
    prices, balances = _inputs(dates, [2.0, 1.8, 1.98])
    daily, event_log = actions.adjust_firm(prices, balances)
    assert pd.isna(daily.ret.iloc[1]) and daily.ret.iloc[2] == pytest.approx(0.1)
    assert daily.ratio.iloc[1] == pytest.approx(0.9)  # raw quote ratio, not adjusted return
    assert daily.shares.tolist() == [100.0, 125.0, 125.0]
    assert "1 observed price row(s)" in event_log[0][-1]


def test_any_unverified_increase_extends_candidate_window_one_quarter_back():
    dates = ["2018-09-28", "2018-10-01", "2018-11-01", "2019-02-12"]
    prices, balances = _inputs(dates, [10.0, 10.0, 5.0, 5.0], (100.0, 200.0))
    daily, event_log = actions.adjust_firm(prices, balances)
    assert daily.ret.isna().all()
    assert "(2018-09-30, 2019-06-14]" in event_log[0][-1]
    assert not daily.event.iloc[0] and daily.event.iloc[1]


def test_overlapping_unknown_can_mask_a_confirmed_event_return():
    dates = ["2018-12-31", "2019-02-12", "2019-06-03", "2019-06-14", "2019-06-17"]
    prices, balances = _inputs(dates, [2.0, 1.8, 1.75, 1.8, 1.98])
    balances = pd.concat(
        [balances, pd.DataFrame({"year": [2019], "quarter": [2], "paid_in_capital": [140.0]})],
        ignore_index=True,
    )
    verified = {(2019, 2): actions.CapitalEvent("2019-06-03", "bonus", 0.0)}
    daily, event_log = actions.adjust_firm(prices, balances, events=verified)
    row = daily.set_index("date").loc["2019-06-03"]
    assert pd.isna(row.ret)
    assert "confirmed" in row.event and "unverified capital increase" in row.event
    assert len(event_log) == 2 and "confirmed" in event_log[-1][-1]


def test_strict_mode_not_blind_to_detected_increase_below_legacy_threshold():
    prices, balances = _inputs(capital=(100.0, 100.5))
    daily, _ = actions.adjust_firm(prices, balances)
    assert daily.ret.isna().all()
    legacy, legacy_events = actions.adjust_firm(prices, balances, unverified_increases="infer")
    assert legacy.ret.iloc[-1] == pytest.approx(-0.1)
    assert not legacy_events


def test_reject_unknown_policy():
    prices, balances = _inputs()
    with pytest.raises(ValueError, match="unverified_increases"):
        actions.adjust_firm(prices, balances, unverified_increases="guess")


def _rights_before_registration(capital=(100.0, 100.0, 125.0)):
    """A 1-for-4 rights issue at 1 TL: ex-date in December, capital registered in Q1."""
    days = pd.bdate_range("2023-09-01", "2024-01-31")
    closes = [10.0 if d < pd.Timestamp("2023-12-20") else 8.2 for d in days]
    prices = pd.DataFrame({"date": days, "close": closes})
    balances = pd.DataFrame({"year": [2023, 2023, 2024], "quarter": [3, 4, 1], "paid_in_capital": list(capital)})
    return prices, balances


def test_unverified_rights_ex_date_before_prior_quarter_end_is_not_a_loss():
    prices, balances = _rights_before_registration()
    daily, _ = actions.adjust_firm(prices, balances)
    ex_day = daily.set_index("date").loc["2023-12-20"]
    assert pd.isna(ex_day.ret)  # the -18% raw drop must not survive as a return
    assert pd.isna(actions.monthly(daily).set_index("ym").loc[202312, "ret"])


def test_verified_rights_ex_date_before_prior_quarter_end_is_accepted():
    prices, balances = _rights_before_registration()
    terms = {(2024, 1): actions.CapitalEvent("2023-12-20", "rights", 1.0)}
    daily, _ = actions.adjust_firm(prices, balances, events=terms)
    # (8.2 * 1.25 - 0.25 * 1) / 10 - 1 = 0
    assert daily.set_index("date").loc["2023-12-20", "ret"] == pytest.approx(0.0, abs=1e-12)
    assert daily.ret.dropna().abs().max() == pytest.approx(0.0, abs=1e-12)


def test_verified_ex_date_two_quarters_early_is_rejected():
    prices, balances = _rights_before_registration()
    terms = {(2024, 1): actions.CapitalEvent("2023-09-29", "rights", 1.0)}
    with pytest.raises(ValueError, match="outside the capital change window"):
        actions.adjust_firm(prices, balances, events=terms)


def test_verified_bonus_keeps_the_narrow_window():
    prices, balances = _rights_before_registration()
    terms = {(2024, 1): actions.CapitalEvent("2023-12-20", "bonus", 0.0)}
    with pytest.raises(ValueError, match="outside the capital change window"):
        actions.adjust_firm(prices, balances, events=terms)


def test_later_verified_event_sets_shares_after_an_earlier_placeholder():
    # Q4 shows an unverified increase (110); the Q1 rights issue (137.5) has a verified December ex-date.
    days = pd.bdate_range("2023-09-01", "2024-04-30")
    prices = pd.DataFrame({"date": days, "close": 10.0})
    balances = pd.DataFrame({"year": [2023, 2023, 2024], "quarter": [3, 4, 1], "paid_in_capital": [100.0, 110.0, 137.5]})
    terms = {(2024, 1): actions.CapitalEvent("2023-12-20", "rights", 1.0)}
    daily, _ = actions.adjust_firm(prices, balances, events=terms)
    assert daily.set_index("date").loc["2024-04-30", "shares"] == pytest.approx(137.5)


def test_verified_events_out_of_quarter_order_are_rejected():
    days = pd.bdate_range("2023-09-01", "2024-04-30")
    prices = pd.DataFrame({"date": days, "close": 10.0})
    balances = pd.DataFrame({"year": [2023, 2023, 2024], "quarter": [3, 4, 1], "paid_in_capital": [100.0, 110.0, 137.5]})
    terms = {
        (2023, 4): actions.CapitalEvent("2023-11-20", "rights", 1.0),
        (2024, 1): actions.CapitalEvent("2023-10-16", "rights", 1.0),
    }
    with pytest.raises(ValueError, match="order of their reporting quarters"):
        actions.adjust_firm(prices, balances, events=terms)
