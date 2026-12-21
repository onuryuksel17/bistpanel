import numpy as np
import pandas as pd
import pytest

from bistpanel import actions, panel


def _items(rows):
    cols = ["code", "year", "quarter", "source", "published", "total_assets", "paid_in_capital", "ytd_revenue",
            "ytd_net_income_parent", "ytd_dividends_paid", "ytd_depreciation"]
    d = pd.DataFrame(rows, columns=cols)
    for c in panel.BALANCE + panel.FLOWS:
        if c not in d:
            d[c] = np.nan
    return d


def _comparable(rows):
    # These invented calendar-year reports explicitly state nominal TL on one
    # unchanged reporting perimeter and have actual (not statutory) release times.
    d = _items(rows)
    ends = [panel.quarter_end(y, q) for y, q in zip(d.year, d.quarter)]
    return d.assign(statement_type="group", comparison_scope="ABCDE:group-A", measurement_basis="TRY:nominal",
                    comparison_ref=[f"fixture-{i}#accounting-note" for i in range(len(d))],
                    period_start=[f"{y}-01-01" for y in d.year], period_end=[t.strftime("%Y-%m-%d") for t in ends],
                    published=[(t + pd.Timedelta(days=29)).strftime("%d.%m.%Y 13:00:00") for t in ends])


def test_publication_date():
    assert panel.publication_date("28.08.2009 15:41:24", 2009, 2) == pd.Timestamp("2009-08-28")
    assert panel.publication_date("", 2019, 1) == pd.Timestamp("2019-03-31") + pd.Timedelta(days=60)
    assert panel.publication_date(None, 2019, 4) == pd.Timestamp("2019-12-31") + pd.Timedelta(days=75)


def test_quarterly_flows_and_ttm():
    rows = []
    for y in (2018, 2019):
        for q in (1, 2, 3, 4):
            rows.append(["ABCDE", y, q, "kap_html", "", 1000, 100, 100 * q, 10 * q, 0, 5 * q])
    p = panel.quarterly_panel(_comparable(rows)).set_index(["year", "quarter"])
    assert p.loc[(2019, 2), "q_revenue"] == 100
    assert p.loc[(2018, 4), "ttm_revenue"] == 400       # Q4: TTM = fiscal year
    assert p.loc[(2019, 3), "ttm_revenue"] == 400       # rolling four quarters
    assert p.loc[(2019, 3), "ttm_net_income"] == 40


def test_ttm_uses_ytd_identity_for_semiannual_reporters():
    # only H1 and FY are reported; Q1/Q3 missing
    rows = [
        ["ABCDE", 2018, 2, "kap_html", "", 1000, 100, 180, 0, 0, 1],
        ["ABCDE", 2018, 4, "kap_html", "", 1000, 100, 400, 0, 0, 1],
        ["ABCDE", 2019, 2, "kap_html", "", 1000, 100, 260, 0, 0, 1],
    ]
    p = panel.quarterly_panel(_comparable(rows)).set_index(["year", "quarter"])
    # TTM(2019H1) = YTD(2019H1) + FY2018 - YTD(2018H1) = 260 + 400 - 180
    assert p.loc[(2019, 2), "ttm_revenue"] == 480
    assert (2019, 1) not in p.index  # quarters without a balance sheet are dropped


def test_duplicate_filings_prefer_primary_then_latest():
    rows = [
        ["ABCDE", 2008, 4, "kap_legacy_previous", "", 900, 100, np.nan, np.nan, np.nan, np.nan],
        ["ABCDE", 2008, 4, "kap_legacy", "01.03.2009 10:00:00", 1000, 100, 400, 40, 0, 4],
        ["ABCDE", 2008, 4, "kap_legacy", "15.04.2009 10:00:00", 1010, 100, 400, 40, 0, 4],
    ]
    p = panel.quarterly_panel(_items(rows).assign(statement_type="group", source_file=["previous", "original", "amendment"]))
    assert p.total_assets.iloc[0] == 1010
    assert p.published.iloc[0] == pd.Timestamp("2009-04-15")


def test_fix_scale_repairs_unit_errors():
    rows = [["ABCDE", 2019, q, "kap_html", "", 1000, 100, 10, 1, 0, 1] for q in (1, 2, 3, 4)]
    d = _items(rows)
    d.loc[2, ["total_assets", "paid_in_capital", "ytd_revenue"]] *= 1000  # one filing labelled in TL instead of thousands
    fixed = panel.fix_scale(d)
    assert fixed.total_assets.tolist() == [1000, 1000, 1000, 1000]
    assert fixed.scale_fix.tolist() == [1, 1, 0.001, 1]


def _prices(path):
    dates = pd.bdate_range("2019-01-01", periods=len(path))
    return pd.DataFrame({"date": dates, "close": path})


def test_bonus_issue_is_neutral():
    # 100% bonus issue: capital doubles, price halves on 2019-02-11
    path = [10.0] * 30 + [5.0] * 60
    it = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100.0, 200.0],
                       "ytd_dividends_paid": [np.nan, np.nan]})
    # Explicitly exercise the legacy inference path; this is not verified.
    with pytest.warns(UserWarning, match="Unverified capital increases"):
        d, log = actions.adjust_firm(_prices(path), it, "ABCDE", unverified_increases="infer")
    ev = d[d.event != ""]
    assert len(ev) == 1 and ev.event.iloc[0].startswith("bonus")
    assert ev.ret.iloc[0] == pytest.approx(0.0)
    assert d.adj_close.iloc[-1] == pytest.approx(10.0)
    assert d.shares.iloc[0] == 100 and d.shares.iloc[-1] == 200
    assert d.mcap.iloc[0] == pytest.approx(d.mcap.iloc[-1])
    assert log and log[0][0] == "ABCDE"


def test_rights_issue_far_from_nominal():
    # 100% rights issue at 1 TL on a 1.2 TL stock: ex-price = (1.2 + 1) / 2 = 1.1, g * R = 1.83 -> "rights"
    path = [1.2] * 30 + [1.1] * 60
    it = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100.0, 200.0],
                       "ytd_dividends_paid": [np.nan, np.nan]})
    with pytest.warns(UserWarning, match="Unverified capital increases"):
        d, _ = actions.adjust_firm(_prices(path), it, unverified_increases="infer")
    ev = d[d.event != ""]
    assert len(ev) == 1 and ev.event.iloc[0].startswith("rights")
    assert ev.ret.iloc[0] == pytest.approx(0.0, abs=1e-12)


@pytest.mark.xfail(strict=True, reason="known limitation: a small rights issue on a high-priced stock looks like a bonus "
                                       "issue from prices alone; needs KAP corporate-action announcements (good first issue)")
def test_small_rights_issue_is_not_mistaken_for_bonus():
    # 25% rights issue at 1 TL on a 2 TL stock: ex-price = (2 + 0.25) / 1.25 = 1.8, g * R = 1.125
    path = [2.0] * 30 + [1.8] * 60
    it = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100.0, 125.0],
                       "ytd_dividends_paid": [np.nan, np.nan]})
    with pytest.warns(UserWarning, match="Unverified capital increases"):
        d, _ = actions.adjust_firm(_prices(path), it, unverified_increases="infer")
    ev = d[d.event != ""]
    assert ev.ret.iloc[0] == pytest.approx(0.0, abs=1e-12)


def test_confirmed_rights_issue_overrides_inference():
    prices = _prices([2.0] * 30 + [1.8] * 20 + [1.5] * 40)
    it = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100.0, 125.0]})
    event = actions.CapitalEvent("2019-02-12", "rights", 1.0)
    d, log = actions.adjust_firm(prices, it, events={(2019, 1): event})
    assert d.ret.iloc[30] == pytest.approx(0)
    assert d.ret.iloc[50] == pytest.approx(1.5 / 1.8 - 1)
    assert d.shares.iloc[29:31].tolist() == [100, 125]
    assert len(log) == 1 and "confirmed" in log[0][-1]


def test_custom_subscription_price_and_bonus():
    prices = _prices([10.0] * 30 + [6.0] * 60)
    it = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100.0, 200.0]})
    for kind, price, expected in [("rights", 2, 0), ("bonus", 0, 0.2)]:
        event = actions.CapitalEvent("2019-02-12", kind, price)
        d, _ = actions.adjust_firm(prices, it, events={(2019, 1): event})
        assert d.ret.iloc[30] == pytest.approx(expected)


@pytest.mark.parametrize(("date", "kind", "price"), [
    ("2019-02-10", "bonus", 0), ("2019-02-12", "rights", 0),
    ("2019-02-12", "bonus", 1), ("2019-02-12", "other", 0),
])
def test_reject_invalid_capital_events(date, kind, price):
    it = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100.0, 125.0]})
    with pytest.raises(ValueError):
        actions.adjust_firm(_prices([2.] * 90), it, events={(2019, 1): actions.CapitalEvent(date, kind, price)})


def test_dividend_added_to_return():
    path = [10.0] * 20 + [9.5] * 40
    it = pd.DataFrame({"year": [2019], "quarter": [1], "paid_in_capital": [100.0], "ytd_dividends_paid": [50.0]})
    with pytest.warns(UserWarning, match="dividend ex-dates are unverified"):
        d, _ = actions.adjust_firm(_prices(path), it, unverified_dividends="infer")
    ev = d[d.event.str.startswith("dividend")]
    assert len(ev) == 1
    # yield = 50 / 100 shares / 10 TL = 5%; raw return -5% -> total return 0
    assert ev.ret.iloc[0] == pytest.approx(0.0)
    m = actions.monthly(d)
    assert set(m.columns) >= {"ret", "adj_close", "mcap", "shares"}
    assert np.prod(1 + m.ret) == pytest.approx(1.0)
