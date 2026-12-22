"""Unit evidence is applied after choosing whole KAP filing vintages."""

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel


@pytest.fixture
def history():
    rows = pd.DataFrame({
        "code": ["TEST"] * 5,
        "year": [2025, 2025, 2025, 2025, 2026],
        "quarter": [1, 2, 3, 4, 1],
        "statement_type": ["group"] * 5,
        "notification_id": [10, 20, 30, 40, 50],
        "unit_to_tl": [1.0, 1000.0, 1.0, 1.0, 1.0],
        "total_assets": [1000.0, 1.1, 1200.0, 1300.0, 1400.0],
        "paid_in_capital": [100.0, 0.1, 100.0, 100.0, 100.0],
        "ytd_revenue": [10.0, 0.025, 45.0, 70.0, 12.0],
        "cash": [1.0, 0.005, np.nan, 8.0, 9.0],
    })
    # Evidence from the fictional originals, not inferred by the library from their TL scale.
    rows["period_start"] = [f"{y}-01-01" for y in rows.year]
    rows["period_end"] = [panel.quarter_end(y, q).strftime("%Y-%m-%d") for y, q in zip(rows.year, rows.quarter)]
    rows["measurement_basis"] = "TRY:nominal"
    rows["comparison_scope"] = "TEST:unchanged-group"
    rows["comparison_ref"] = [f"fixture-{n}#nominal-and-period" for n in rows.notification_id]
    times = {
        10: "2025-05-02T12:00:00+03:00",
        20: "2025-08-02T12:00:00+03:00",
        30: "2025-11-02T12:00:00+03:00",
        40: "2026-03-02T12:00:00+03:00",
        50: "2026-05-02T12:00:00+03:00",
    }
    return rows, times


CUTOFF = "2026-05-02T09:00:00Z"


def test_explicit_units_and_formula_with_no_heuristic(history, monkeypatch):
    filings, times = history
    original = filings.copy(deep=True)

    def no_median(*args):
        pytest.fail("the cross-history unit heuristic must not be called")

    monkeypatch.setattr(panel, "fix_scale", no_median)
    q = panel.quarterly_panel_as_of(filings, times, CUTOFF)
    # Q2 was in thousands of TL: 0.025 * 1000 = 25 YTD, minus Q1's 10.
    assert q.q_revenue.tolist() == pytest.approx([10, 15, 20, 25, 12])
    assert q.ttm_revenue.iloc[-2:].tolist() == pytest.approx([70, 72])
    assert q.paid_in_capital.tolist() == pytest.approx([100] * 5)
    assert q.total_assets.iloc[1] == pytest.approx(1100)
    assert q.cash.iloc[1] == pytest.approx(5)
    assert pd.isna(q.cash.iloc[2])
    assert q.published.iloc[-1] == pd.Timestamp("2026-05-02")  # input has no published field
    pd.testing.assert_frame_equal(filings, original)


@pytest.mark.parametrize("shuffle", [0, 1, 2])
def test_future_filings_and_amendments_cannot_change_any_snapshot_result(history, shuffle):
    filings, times = history
    expected = panel.quarterly_panel_as_of(filings, times, CUTOFF)
    future = pd.concat(
        [
            filings.iloc[[2]].assign(notification_id=60, cash=700, unit_to_tl=np.nan),
            *[
                filings.iloc[[0]].assign(
                    notification_id=70 + i, year=2027, quarter=i + 1,
                    total_assets=10_000_000.0, paid_in_capital=100_000.0, unit_to_tl=1.0,
                )
                for i in range(4)
            ],
            filings.iloc[[0]].assign(notification_id=74, year=2028, paid_in_capital=100_000.0, unit_to_tl=1.0),
        ],
        ignore_index=True,
    )
    extra_times = {nid: "2028-06-02T12:00:00+03:00" for nid in future.notification_id}
    augmented = pd.concat([filings, future], ignore_index=True).sample(frac=1.0, random_state=shuffle)
    got = panel.quarterly_panel_as_of(augmented, {**times, **extra_times}, CUTOFF)
    pd.testing.assert_frame_equal(got, expected)
    assert pd.isna(got.cash.iloc[2])


def test_inclusive_cutoff_uses_one_whole_revision_and_no_field_fill(history):
    filings, times = history
    revision = filings.iloc[[1]].assign(notification_id=21, unit_to_tl=1.0, paid_in_capital=100.0,
                                        ytd_revenue=28.0, total_assets=1100.0, cash=np.nan)
    filings = pd.concat([revision, filings], ignore_index=True)
    times[21] = "2025-08-02T18:42:36+03:00"
    previous = panel.quarterly_panel_as_of(filings, times, "2025-08-02T15:42:35Z")
    revised = panel.quarterly_panel_as_of(filings, times, "2025-08-02T15:42:36Z")
    assert previous.iloc[-1].q_revenue == pytest.approx(15)
    assert previous.iloc[-1].cash == pytest.approx(5)
    assert revised.iloc[-1].q_revenue == pytest.approx(18)
    assert pd.isna(revised.iloc[-1].cash)


def test_exact_thousandfold_capital_step_blanks_only_the_unsupported_capital(history):
    # A22/K49: total assets prove the filing's scale, so only the capital cell is in doubt.
    filings, times = history
    filings = filings.iloc[[0, 2, 3, 4]].copy()
    filings.loc[filings.notification_id.ne(10), "paid_in_capital"] *= 1000
    q = panel.quarterly_panel_as_of(filings, times, CUTOFF)
    assert pd.isna(q.paid_in_capital.iloc[0]) and q.paid_in_capital.iloc[1:].tolist() == [100_000, 100_000, 100_000]
    assert q.total_assets.tolist() == [1000, 1200, 1300, 1400]
    assert not q.unit_suspect_1000.any() and q.capital_suspect_1000.tolist() == [True, False, False, False]


def test_declared_tl_does_not_exempt_a_thousandfold_total_asset_jump(history):
    # Same inputs as the historical capital+assets case. A known conversion
    # factor does not establish that the filer actually reported the declared units.
    filings, times = history
    filings = filings.iloc[[0, 2, 3, 4]].copy()
    filings.loc[filings.notification_id.ne(10), ["paid_in_capital", "total_assets"]] *= 1000
    with pytest.warns(UserWarning, match="unit_suspect_1000"):
        q = panel.quarterly_panel_as_of(filings, times, CUTOFF)
    assert q.unit_suspect_1000.tolist() == [True, False, False, False]
    assert q.loc[q.unit_suspect_1000, ["paid_in_capital", "total_assets", "q_revenue"]].isna().all().all()
    assert q.total_assets.iloc[1:].tolist() == [1_200_000, 1_300_000, 1_400_000]
    assert q.paid_in_capital.iloc[1:].tolist() == [100_000, 100_000, 100_000]


@pytest.mark.parametrize("scale", [None, np.nan, np.inf, -1, 0, "unknown", True, 1.0j, pd.Timestamp("2025-01-01"), np.timedelta64(1, "D")])
def test_missing_or_invalid_selected_multiplier_fails(history, scale):
    filings, times = history
    filings["unit_to_tl"] = filings.unit_to_tl.astype(object)
    filings.loc[filings.notification_id.eq(20), "unit_to_tl"] = scale
    with pytest.raises(ValueError, match="unit_to_tl"):
        panel.quarterly_panel_as_of(filings, times, CUTOFF)


def test_equal_visible_publication_times_fail(history):
    filings, times = history
    duplicate = filings.iloc[[1]].assign(notification_id=200)
    same_quarter = pd.concat([filings, duplicate], ignore_index=True)
    with pytest.raises(ValueError, match="ambiguous"):
        panel.quarterly_panel_as_of(same_quarter, {**times, 200: times[20]}, CUTOFF)


@pytest.mark.parametrize("scope", [None, "", "unknown", "pdf", "solo"])
def test_unknown_or_mixed_selected_statement_scope_fails(history, scope):
    filings, times = history
    filings.loc[filings.notification_id.eq(20), "statement_type"] = scope
    with pytest.raises(ValueError, match="statement_type"):
        panel.quarterly_panel_as_of(filings, times, CUTOFF)


def test_mixed_statement_scope_same_period_is_not_merged(history):
    filings, times = history
    solo = filings.iloc[[1]].assign(notification_id=200, statement_type="solo")
    mixed = pd.concat([filings, solo], ignore_index=True)
    with pytest.raises(ValueError, match="statement_type"):
        panel.quarterly_panel_as_of(mixed, {**times, 200: times[20]}, CUTOFF)


def test_missing_timestamp_cannot_be_dated_by_period_or_guessed(history):
    filings, times = history
    with pytest.raises(ValueError, match="timestamp"):
        panel.quarterly_panel_as_of(filings, {**times, 40: pd.NaT}, CUTOFF)
    with pytest.raises(ValueError, match="timestamp"):
        panel.quarterly_panel_as_of(filings, {key: value for key, value in times.items() if key != 40}, CUTOFF)
    with pytest.raises(ValueError, match="timestamp"):
        panel.quarterly_panel_as_of(filings, times, pd.NaT)


def test_empty_snapshot_does_not_require_future_unit_evidence(history):
    filings, times = history
    unavailable = panel.quarterly_panel_as_of(filings.drop(columns="unit_to_tl"), times, "2025-05-02T08:59:59Z")
    assert unavailable.empty


def test_nonfinite_monetary_value_cannot_enter_snapshot(history):
    filings, times = history
    filings.loc[filings.notification_id.eq(20), "ytd_revenue"] = 1e308
    with pytest.raises(ValueError, match="nonfinite"):
        panel.quarterly_panel_as_of(filings, times, CUTOFF)


def test_legacy_history_median_can_move_when_supplied_future_rows(history):
    filings, _ = history
    amounts = filings.assign(paid_in_capital=filings.paid_in_capital * filings.unit_to_tl)
    high = pd.DataFrame({"paid_in_capital": [100_000.0] * 6})
    old = panel.fix_scale(amounts)
    broad = panel.fix_scale(pd.concat([amounts, high], ignore_index=True))
    assert old.paid_in_capital.iloc[0] == 100
    assert broad.paid_in_capital.iloc[0] == 100_000


@pytest.mark.parametrize(("field", "value"), [("year", 2025.5), ("year", True), ("year", np.inf),
                                                 ("year", "2025"), ("quarter", True), ("quarter", 0),
                                                 ("quarter", 1.5), ("quarter", "1")])
def test_invalid_visible_period_cannot_silently_move_a_filing(history, field, value):
    filings, times = history
    filings[field] = filings[field].astype(object)
    filings.loc[0, field] = value
    with pytest.raises(ValueError, match=rf"selected filing {field} must be an integer"):
        panel.quarterly_panel_as_of(filings, times, CUTOFF)
