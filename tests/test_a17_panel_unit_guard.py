"""K36/K49: neighbouring filings decide which side of a ~1,000x step is quarantined; never auto-rescale."""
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
    ([1e8, 1e5, 1e5, 1e8], [True, True, True, True]),       # two filings against two
    ([1e8, 1e8, 1e5, 1e5, 1e8], [False, False, True, True, False]),
    ([1e5, 1e8, 1e5], [False, True, False]),
    ([1e5, 1e8, 1e8], [True, False, False]),
    ([1e8, 1e5, 1e5], [True, False, False]),
    ([1e8, 1e8, 1e5], [False, True, True]),                 # the next filing has to decide
    ([1e5, 1e5, 1e8, 1e8], [True, True, True, True]),
    ([1e8, 1e8, 1e8, 1e5, 1e5], [False, False, True, True, True]),
    ([1e8, 1e8, 1e8, 1e5, 1e5, 1e5, 2.5e8], [False, False, False, True, True, True, False]),
    ([1e5, 2.27e8, 3.27e5, 4e8], [False, True, True, True]),  # levels alternate without a majority
    ([1e8, 1e5, 1e8, 1e8, 1e5, 1e8], [False, True, False, False, True, False]),
    ([1e8, 1e5, 3.1e8, 3.1e8], [True, True, False, False]),  # the return is not close enough to clear 1e8
    ([1e5, 1e8, 1e8, 1e8, 1e8, 1e5], [True, False, False, False, True, True]),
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
    assert p.quarter.tolist() == [i % 4 + 1 for i in range(len(rows))]
    assert p.published.notna().all()


@pytest.mark.parametrize("factor,flag", [(500., True), (2000., True), (1/500., True), (1/2000., True),
                                         (499., False), (2001., False), (1/499., False), (1/2001., False),
                                         (3., False), (10., False)])
def test_inclusive_ratio_and_reciprocal_boundaries(factor, flag):
    p, _ = run([make(1, 1_000_000.), make(2, 1_000_000. * factor)])
    assert p.unit_suspect_1000.tolist() == [flag, flag]  # two filings cannot tell which one is wrong


def test_last_clean_baseline_spans_missing_periods_but_never_unknown_scope_or_company():
    rows = [make(1, 1e8, statement_type="Konsolide"), make(4, 1e5, statement_type="Consolidated"),
            make(2, 1e5, statement_type="solo"), make(3, 1e5, statement_type="not reported"),
            make(4, 1e5, code="ZZOTHER", notification_id=204)]
    p, _ = run(rows)
    assert dict(zip(zip(p.code, p.quarter), p.unit_suspect_1000)) == {
        ("ZZTEST", 1): True, ("ZZTEST", 2): False, ("ZZTEST", 3): False, ("ZZTEST", 4): True, ("ZZOTHER", 4): False}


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
    assert earlier.unit_suspect_1000.tolist() == [True, True]
    current, notes = run([good, bad, later], pit=True, cutoff="2024-08-20T11:00:00")
    assert current.unit_suspect_1000.tolist() == [False, False] and not notes
    assert current.total_assets.tolist() == [100_000_000., 103_000_000.]


@pytest.mark.parametrize("pit", [False, True])
def test_late_previous_period_opens_the_question_only_once_both_exist(pit):
    q1 = make(1, 1e8, published="25.09.2024 17:30:00")
    q2 = make(2, 1e5, published="25.08.2024 10:30:00")
    if pit:
        early, notes = run([q2, q1], pit=True, cutoff="2024-09-25T17:29:59")
        assert early.unit_suspect_1000.tolist() == [False] and not notes
    p, notes = run([q2, q1], pit=pit)
    assert p.unit_suspect_1000.tolist() == [True, True] and notes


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
@pytest.mark.parametrize("amended_q1,flags", [(100_000_000., [True, True]), (101_000_000., [True, True]), (100_000., [False, False])])
def test_a_q1_amendment_settles_the_step_only_by_agreeing_with_q2(pit, amended_q1, flags):
    q1 = make(1, 1e8, published="30.04.2024 10:00:00")
    q2 = make(2, 1e5, published="30.07.2024 10:00:00")
    later = {**q1, "notification_id": 901, "source_file": "ZZTEST_901", "published": "20.09.2024 10:00:00", "total_assets": amended_q1}
    early, _ = run([q1, q2], pit=pit, cutoff="2024-08-02T12:00:00")
    seen, _ = run([later, q2, q1], pit=pit, cutoff="2024-09-21T12:00:00")
    assert early.unit_suspect_1000.tolist() == [True, True]
    assert seen.unit_suspect_1000.tolist() == flags and seen.total_assets.isna().tolist() == flags


@pytest.mark.parametrize("pit", [False, True])
def test_prior_revision_only_applies_to_later_filings_and_never_retroactively_taints(pit):
    q1 = make(1, 1e8, published="30.04.2024 10:00:00")
    q2 = make(2, 1.1e8, published="30.07.2024 10:00:00")
    q1_new = {**q1, "notification_id": 911, "source_file": "ZZTEST_911", "total_assets": 1e5, "published": "20.09.2024 10:00:00"}
    q2_new = {**q2, "notification_id": 912, "source_file": "ZZTEST_912", "published": "21.09.2024 10:00:00"}
    before_q2_new, _ = run([q1_new, q1, q2], pit=pit, cutoff="2024-09-20T12:00:00")
    assert before_q2_new.unit_suspect_1000.tolist() == [True, True]  # two filings in force, two levels
    after, _ = run([q2_new, q1_new, q1, q2], pit=pit, cutoff="2024-09-21T12:00:00")
    assert after.unit_suspect_1000.tolist() == [True, True]


@pytest.mark.parametrize("pit", [False, True])
@pytest.mark.parametrize("amounts,revised,corrected,flags", [
    ([1e5, 1e5, 1e8, 1e8, 1e8], 2, 1e8, [True, False, False, False, False]),
    ([1e5, 1e5], 1, 1e8, [True, True]),
    ([1e8, 1e8, 1e5, 1e5], 3, 1e8, [False, False, True, True]),
    ([1e8, 1e8, 1e5, 1e5], 4, 1e8, [False, False, True, False]),
])
def test_a_corrected_filing_is_never_outvoted_by_its_own_old_version(pit, amounts, revised, corrected, flags):
    rows = [make(i, x) for i, x in enumerate(amounts, 1)]
    rows.append({**rows[revised - 1], "notification_id": 940, "source_file": "ZZTEST_940", "total_assets": corrected,
                 "published": "20.11.2026 10:00:00"})
    p, _ = run(rows, pit=pit)
    assert p.unit_suspect_1000.tolist() == flags


@pytest.mark.parametrize("levels", ["".join("HL"[int(b)] for b in f"{i:06b}") for i in range(64)])
def test_two_levels_are_never_both_shown_across_an_open_step(levels):
    p, _ = run([make(i, 1e8 if c == "H" else 1e5) for i, c in enumerate(levels, 1)])
    shown = [c for c, f in zip(levels, p.unit_suspect_1000) if not f]
    counts = {c: levels.count(c) for c in "HL"}
    if "HL" in levels or "LH" in levels:
        # Only the level with more filings behind it may survive a step it takes part in.
        assert len(set(shown)) <= 1, (levels, p.unit_suspect_1000.tolist())
        assert not shown or counts[shown[0]] * 2 > len(levels)
    else:
        assert shown == list(levels)

@pytest.mark.parametrize("include_future", [False, True])
def test_smaller_first_period_is_not_quarantined_until_larger_filing_becomes_visible(include_future):
    q1 = make(1, 100_000., published="30.04.2024 10:00:00")
    later = make(2, 100_000_000., published="30.07.2024 14:20:01.125")
    inputs = [q1, later] if include_future else [q1]
    before, notes = run(inputs, pit=True, cutoff="2024-07-30T11:20:01.124999Z")
    assert before.total_assets.tolist() == [100_000.] and before.unit_suspect_1000.tolist() == [False] and not notes
    at, notes = run(inputs, pit=True, cutoff="2024-07-30T11:20:01.125Z")
    if include_future:
        assert at.unit_suspect_1000.tolist() == [True, True] and notes
        assert at.total_assets.isna().all()
        third = make(3, 101_000_000., published="30.10.2024 10:00:00")
        solved, _ = run([*inputs, third], pit=True, cutoff="2024-10-30T10:00:00")
        assert solved.unit_suspect_1000.tolist() == [True, False, False] and solved.total_assets.iloc[1] == 100_000_000.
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
    assert p.unit_suspect_1000.tolist() == [expected, expected]
    assert pd.isna(p.total_assets.iloc[0]) if expected else p.total_assets.iloc[0] == new_prior

def test_a_large_disclosure_does_not_recursively_quarantine_every_previous_small_quarter():
    xs = [100_000., 100_001., 100_000_000.]
    result, _ = run([make(i, value) for i, value in enumerate(xs, 1)])
    assert result.unit_suspect_1000.tolist() == [False, True, True]


@pytest.mark.parametrize("capital,flags", [
    ([1e7, 1e7, 1e4, 1e7], [False, False, True, False]), ([1e4, 1e4, 1e7, 1e4], [False, False, True, False]),
    ([1e7, 1e4], [True, True]), ([5e7, 5e4, 5e4], [True, False, False]),
    ([1e7, 1e7, 4.01e9, 4.01e9], [False] * 4), ([1e7, 1e7, 9.9e9, 1e7], [False] * 4), ([1e7, 1e7, 1.006e10, 1e7], [False] * 4),
])
@pytest.mark.parametrize("pit", [False, True])
def test_exact_thousandfold_capital_alone_blanks_only_that_field(capital, flags, pit):
    rows = [make(i, 1e8 + i, paid_in_capital=c) for i, c in enumerate(capital, 1)]
    p, notes = run(rows, pit=pit)
    assert not notes and not p.unit_suspect_1000.any() and p.total_assets.notna().all()
    assert p.capital_suspect_1000.tolist() == flags
    assert p.paid_in_capital.isna().tolist() == flags


def test_a_quarantined_filing_is_no_baseline_for_the_capital_screen():
    rows = [make(1, 1e8, paid_in_capital=1e7), make(2, 1e5, paid_in_capital=1e4), make(3, 1e8, paid_in_capital=1e7)]
    p, _ = run(rows)
    assert p.unit_suspect_1000.tolist() == [False, True, False] and not p.capital_suspect_1000.any()
    assert p.paid_in_capital.iloc[[0, 2]].tolist() == [1e7, 1e7]


@pytest.mark.parametrize("pit", [False, True])
def test_no_snapshot_uses_a_filing_released_after_its_cutoff(pit):
    amounts = [1e8, 1e8, 1e5, 1e5, 1e5, 1.2e8]
    rows = [make(i, x, published=f"{10 + i}.0{i}.2026 10:00:00") for i, x in enumerate(amounts, 1)]
    for seen in range(1, len(rows) + 1):
        cut = f"2026-0{seen}-{10 + seen}T10:00:00"
        full, _ = run(rows, pit=True, cutoff=cut)
        only, _ = run(rows[:seen], pit=True, cutoff=cut)
        pd.testing.assert_frame_equal(full, only)
    assert run(rows, pit=pit, cutoff="2026-06-16T10:00:00")[0].unit_suspect_1000.tolist() == [True] * 6
