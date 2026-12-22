"""K36/K38: visible balance-sheet evidence quarantines the smaller filing; never auto-rescale."""
import warnings

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel

from .test_a17_panel_contract import filing


def make(i, amount, **changes):
    year, quarter = 2024 + (i - 1) // 4, (i - 1) % 4 + 1
    end = panel.quarter_end(year, quarter)
    money = {key: float(10 * i) for key in panel.BALANCE + panel.FLOWS}
    money.update(total_assets=amount, current_3m_start=f"{year}-{3 * quarter - 2:02d}-01",
                 current_3m_end=end.date().isoformat(), reported_revenue_method="reported_3m",
                 reported_q_revenue=float(10 if i == 1 else 88))
    return filing(year, quarter, 100 + i, **{**money, **changes})


def run(rows, *, pit=False, cutoff="2027-04-01T15:00:00", fix=False):
    with warnings.catch_warnings(record=True) as log:
        warnings.simplefilter("always", UserWarning)
        data = pd.DataFrame(rows)
        result = (panel.quarterly_panel_as_of(data, cutoff=cutoff) if pit else panel.quarterly_panel(data, fix_units=fix))
    return result, [w for w in log if "unit_suspect_1000" in str(w.message)]


@pytest.mark.parametrize("amounts,flags", [
    ([1e8, 1e8, 1e5, 1e8], [False, False, True, False]),
    ([1e8, 1e5, 1e5, 1e8], [False, True, True, False]),
    ([1e5, 1e8, 1e5], [True, False, True]),
    ([1e5, 1e8, 1e8], [True, False, False]),
    ([1e8, 1e5, 1e5], [False, True, True]),
    ([1e5, 3e5, 3e6], [False, False, False]),
])
@pytest.mark.parametrize("path", ["ordered", "shuffled", "pit", "opted_scale"])
def test_only_suspect_filings_are_retained_as_empty_rows_and_never_reused(amounts, flags, path):
    rows = [make(i, amount) for i, amount in enumerate(amounts, 1)]
    p, notes = run(rows[::-1] if path == "shuffled" else rows, pit=path == "pit", fix=path == "opted_scale")
    assert p.unit_suspect_1000.tolist() == flags
    assert bool(notes) == any(flags)
    amounts_out = [c for c in p if c in panel.BALANCE or c.startswith(("q_", "ytd_", "ttm_"))]
    assert {"total_assets", "cash", "paid_in_capital", "q_revenue", "q_cfo", "ttm_operating_profit"} <= set(amounts_out)
    assert p.loc[p.unit_suspect_1000, amounts_out].isna().all().all()
    assert p.loc[~p.unit_suspect_1000, "total_assets"].tolist() == [n for n, f in zip(amounts, flags) if not f]
    assert p.quarter.tolist() == list(range(1, len(rows) + 1))
    assert p.published.notna().all()


@pytest.mark.parametrize("factor,flag", [(500., True), (2000., True), (1/500., True), (1/2000., True),
                                         (499., False), (2001., False), (1/499., False), (1/2001., False),
                                         (3., False), (10., False)])
def test_inclusive_ratio_and_reciprocal_boundaries(factor, flag):
    p, _ = run([make(1, 1_000_000.), make(2, 1_000_000. * factor)])
    assert p.unit_suspect_1000.tolist() == [flag and factor > 1, flag and factor < 1]


def test_last_clean_baseline_spans_missing_periods_but_never_unknown_scope_or_company():
    rows = [make(1, 1e8, statement_type="Konsolide"), make(4, 1e5, statement_type="Consolidated"),
            make(2, 1e5, statement_type="solo"), make(3, 1e5, statement_type="not reported"),
            make(4, 1e5, code="ZZOTHER", notification_id=204)]
    p, _ = run(rows)
    assert dict(zip(zip(p.code, p.quarter), p.unit_suspect_1000)) == {
        ("ZZTEST", 1): False, ("ZZTEST", 2): False, ("ZZTEST", 3): False, ("ZZTEST", 4): True, ("ZZOTHER", 4): False}


@pytest.mark.parametrize("invalid", [np.nan, 0., -7., np.inf, True])
def test_only_positive_finite_nonboolean_assets_can_be_a_clean_baseline(invalid):
    p, _ = run([make(1, 1e8), make(2, invalid), make(3, 1e5)])
    assert p.loc[p.quarter.eq(3), "unit_suspect_1000"].item()


def test_vintage_selection_precedes_screening_and_ignores_visible_unit_scale_changes():
    good = make(1, 1e8)
    bad = make(2, 1e5, published="10.08.2024 11:00:00")
    later = {**bad, "notification_id": 190, "total_assets": 103_000., "unit_to_tl": 1000.,
             "source_file": "ZZTEST_190", "published": "20.08.2024 11:00:00"}
    earlier, _ = run([later, bad, good], pit=True, cutoff="2024-08-19T22:00:00")
    expected, _ = run([good, bad], pit=True, cutoff="2024-08-19T22:00:00")
    pd.testing.assert_frame_equal(earlier, expected)
    assert earlier.unit_suspect_1000.tolist() == [False, True]
    current, notes = run([good, bad, later], pit=True, cutoff="2024-08-20T11:00:00")
    assert current.unit_suspect_1000.tolist() == [False, False] and not notes
    assert current.total_assets.tolist() == [100_000_000., 103_000_000.]


@pytest.mark.parametrize("pit", [False, True])
def test_first_late_previous_period_can_only_screen_the_smaller_filing_once_both_exist(pit):
    q1 = make(1, 1e8, published="25.09.2024 17:30:00")
    q2 = make(2, 1e5, published="25.08.2024 10:30:00")
    if pit:
        early, notes = run([q2, q1], pit=True, cutoff="2024-09-25T17:29:59")
        assert early.unit_suspect_1000.tolist() == [False] and not notes
    p, notes = run([q2, q1], pit=pit)
    assert p.unit_suspect_1000.tolist() == [False, True] and notes


def test_suspect_period_is_not_an_operand_in_a_future_known_quarter_or_ttm():
    amounts = [1e8, 1e8, 1e8, 1e5, 1e8]
    rows = [make(i, x) for i, x in enumerate(amounts, 1)]
    out, _ = run(rows)
    assert out.unit_suspect_1000.tolist() == [False, False, False, True, False]
    assert out.iloc[-1].q_cfo == 50 and pd.isna(out.iloc[-1].ttm_cfo)
    assert pd.isna(out.iloc[-1].ttm_operating_profit)


def test_quarantine_wins_even_when_the_old_capital_heuristic_would_scale_the_row():
    rows = [make(1, 1e8, paid_in_capital=1e6), make(2, 1e5, paid_in_capital=1e3), make(3, 1e8, paid_in_capital=1e6)]
    assert panel.fix_scale(pd.DataFrame(rows)).total_assets.tolist() == [1e8, 1e8, 1e8]
    out, notes = run(rows, fix=True)
    assert notes and out.unit_suspect_1000.tolist() == [False, True, False]
    assert pd.isna(out.total_assets.iloc[1]) and pd.isna(out.paid_in_capital.iloc[1])


@pytest.mark.parametrize("pit", [False, True])
@pytest.mark.parametrize("amended_q1", [100_000_000., 101_000_000., 100_000.])
def test_later_q1_amendment_cannot_unmask_an_unchanged_q2(pit, amended_q1):
    q1 = make(1, 1e8, published="30.04.2024 10:00:00")
    q2 = make(2, 1e5, published="30.07.2024 10:00:00")
    later = {**q1, "notification_id": 901, "source_file": "ZZTEST_901", "published": "20.09.2024 10:00:00", "total_assets": amended_q1}
    early, _ = run([q1, q2], pit=pit, cutoff="2024-08-02T12:00:00")
    seen, _ = run([later, q2, q1], pit=pit, cutoff="2024-09-21T12:00:00")
    assert early.unit_suspect_1000.tolist() == [False, True]
    assert seen.total_assets.iloc[0] == amended_q1
    assert seen.unit_suspect_1000.tolist() == [False, True] and pd.isna(seen.total_assets.iloc[1])


@pytest.mark.parametrize("pit", [False, True])
def test_prior_revision_only_applies_to_later_filings_and_never_retroactively_taints(pit):
    q1 = make(1, 1e8, published="30.04.2024 10:00:00")
    q2 = make(2, 1.1e8, published="30.07.2024 10:00:00")
    q1_new = {**q1, "notification_id": 911, "source_file": "ZZTEST_911", "total_assets": 1e5, "published": "20.09.2024 10:00:00"}
    q2_new = {**q2, "notification_id": 912, "source_file": "ZZTEST_912", "published": "21.09.2024 10:00:00"}
    before_q2_new, _ = run([q1_new, q1, q2], pit=pit, cutoff="2024-09-20T12:00:00")
    assert before_q2_new.unit_suspect_1000.tolist() == [True, False]
    after, _ = run([q2_new, q1_new, q1, q2], pit=pit, cutoff="2024-09-21T12:00:00")
    assert after.unit_suspect_1000.tolist() == [True, False]

@pytest.mark.parametrize("include_future", [False, True])
def test_smaller_first_period_is_not_quarantined_until_larger_filing_becomes_visible(include_future):
    q1 = make(1, 100_000., published="30.04.2024 10:00:00")
    later = make(2, 100_000_000., published="30.07.2024 14:20:01.125")
    inputs = [q1, later] if include_future else [q1]
    before, notes = run(inputs, pit=True, cutoff="2024-07-30T11:20:01.124999Z")
    assert before.total_assets.tolist() == [100_000.] and before.unit_suspect_1000.tolist() == [False] and not notes
    at, notes = run(inputs, pit=True, cutoff="2024-07-30T11:20:01.125Z")
    if include_future:
        assert at.unit_suspect_1000.tolist() == [True, False] and notes
        assert pd.isna(at.total_assets.iloc[0]) and at.total_assets.iloc[1] == 100_000_000.
        assert pd.isna(at.q_cfo.iloc[1])  # Never use the quarantined previous CFO to compute a change.
    else:
        pd.testing.assert_frame_equal(before, at)


@pytest.mark.parametrize("pit", [False, True])
@pytest.mark.parametrize("new_prior,expected", [(100_000., True), (100_000_000., False)])
def test_visible_larger_successor_preserves_a_reissued_small_prior_but_allows_a_genuine_correction(pit, new_prior, expected):
    low = make(1, 100_000., published="30.04.2024 10:00:00")
    high = make(2, 100_000_000., published="30.07.2024 10:00:00")
    reissued = {**low, "notification_id": 930, "source_file": "ZZTEST_930", "total_assets": new_prior, "published": "20.09.2024 10:00:00"}
    p, _ = run([reissued, high, low], pit=pit, cutoff="2024-09-21T10:00:00")
    assert p.unit_suspect_1000.tolist() == [expected, False]
    assert pd.isna(p.total_assets.iloc[0]) if expected else p.total_assets.iloc[0] == new_prior

def test_a_large_disclosure_does_not_recursively_quarantine_every_previous_small_quarter():
    xs = [100_000., 100_001., 100_000_000.]
    result, _ = run([make(i, value) for i, value in enumerate(xs, 1)])
    assert result.unit_suspect_1000.tolist() == [False, True, False]
