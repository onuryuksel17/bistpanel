"""Synthetic A17 boundaries: the disclosure day, reporting scope and source section are evidence."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel


def filing(year=2024, q=1, nid=1, **changes):
    end = panel.quarter_end(year, q)
    return {**dict.fromkeys(panel.BALANCE + panel.FLOWS, np.nan), "code": "ZZTEST", "year": year, "quarter": q,
            "source": "kap_html", "source_file": f"ZZTEST_{nid}", "notification_id": nid,
            "statement_type": "consolidated", "published": (end + pd.Timedelta(days=41)).strftime("%d.%m.%Y 11:00:00"),
            "total_assets": 124., "unit_to_tl": 1., "period_start": f"{year}-01-01", "period_end": end.date().isoformat(),
            "measurement_basis": "TRY:nominal", "comparison_scope": "ZZTEST:perimeter-A", "comparison_ref": f"mock-{nid}#basis",
            **changes}


@pytest.mark.parametrize("old,new,scope", [
    ("Konsolide", "Consolidated", "consolidated"), ("group", "KONSOLİDE", "consolidated"),
    ("Solo", "Konsolide Olmayan", "solo"), ("NON-CONSOLIDATED", "standalone", "solo"),
    ("separate", "bireysel", "solo"),
])
def test_statement_scope_aliases_pick_one_whole_revision(old, new, scope):
    rows = pd.DataFrame([filing(nid=22, statement_type=new, ytd_cfo=np.nan, published="23.05.2024 12:00:00"),
                         filing(nid=11, statement_type=old, ytd_cfo=80., published="22.05.2024 12:00:00")])
    cutoff = "2024-05-24T19:00:00"
    snapshot = panel.filings_as_of(rows, cutoff=cutoff)
    assert snapshot.notification_id.tolist() == [22]
    assert snapshot.statement_type.item() == scope
    assert pd.isna(snapshot.ytd_cfo.item())  # never backfill from the other filing
    result = panel.quarterly_panel_as_of(rows, cutoff=cutoff)
    assert len(result) == 1 and pd.isna(result.ytd_cfo.item())


def test_different_scope_never_becomes_a_revision_or_an_alias_for_unknown():
    rows = pd.DataFrame([filing(nid=1, statement_type="Consolidated"), filing(nid=2, statement_type="NON-CONSOLIDATED")])
    cutoff = "2024-06-20T12:00:00"
    assert set(panel.filings_as_of(rows, cutoff=cutoff).statement_type) == {"consolidated", "solo"}
    with pytest.raises(ValueError, match="statement_type"):
        panel.quarterly_panel_as_of(rows, cutoff=cutoff)
    unknown = rows.iloc[:1].assign(statement_type="unexpected memo")
    assert pd.isna(panel.filings_as_of(unknown, cutoff=cutoff).statement_type.item())
    with pytest.raises(ValueError, match="statement_type"):
        panel.quarterly_panel_as_of(unknown, cutoff=cutoff)


@pytest.mark.parametrize("raw", ["01.05.2024", "2024-05-01", date(2024, 5, 1),
                                 pd.Timestamp("2024-05-01"), pd.Timestamp("2024-05-01", tz="Europe/Istanbul").tz_convert("UTC")])
def test_observed_day_is_not_a_statutory_estimate_or_a_release_instant(raw):
    rows = pd.DataFrame([filing(published=raw)])
    descriptive = panel.quarterly_panel(rows)
    assert descriptive.publication_date_source.item() == "date_only" and pd.isna(descriptive.published_at.item())
    assert descriptive.published.item() == pd.Timestamp("2024-05-01")
    for fn in (panel.filings_as_of, panel.quarterly_panel_as_of):
        with pytest.raises(ValueError, match="timestamp"):
            fn(rows, cutoff="2024-05-02T09:00:00")
        assert fn(rows, cutoff="2024-05-01T20:59:59.999999Z", allow_estimated_publication=True).empty
        result = fn(rows, cutoff="2024-05-01T21:00:00Z", allow_estimated_publication=True)
        assert result.publication_date_source.item() == "date_only"
        assert pd.isna(result.published_at.item())
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(panel.filings_as_of(rows, cutoff="2024-05-02T12:00:00", allow_estimated_publication=True),
                            cutoff="2024-05-03T12:00:00")


@pytest.mark.parametrize("helper", [panel.filings_as_of, panel.quarterly_panel_as_of])
def test_date_only_is_a_real_lower_bound_and_not_an_order_for_competing_revisions(helper):
    rev = filing(nid=2, published="01.05.2024", publication_date_source="date_only", published_at="2024-05-01T00:00:00")
    original = filing(nid=1, published="30.04.2024 11:00:00")
    with pytest.raises(ValueError, match="timestamp"):
        helper(pd.DataFrame([rev]), cutoff="2024-05-03T12:00:00")
    with pytest.raises(ValueError, match="contradict"):
        helper(pd.DataFrame([rev]), {2: "2024-04-30T19:00:00"}, cutoff="2024-05-03T12:00:00")
    with pytest.raises(ValueError, match="revision|ambiguous"):
        helper(pd.DataFrame([original, rev]), cutoff="2024-05-03T12:00:00", allow_estimated_publication=True)
    # Supplying genuine second-precision metadata supersedes the date-only label at the actual instant.
    mapping = {2: "2024-05-01T18:40:00"}
    assert helper(pd.DataFrame([rev]), mapping, "2024-05-01T15:39:59Z").empty
    result = helper(pd.DataFrame([rev]), mapping, "2024-05-01T15:40:00Z")
    assert result.publication_date_source.item() == "actual"
    assert result.published_at.item() == pd.Timestamp("2024-05-01T15:40:00Z")


def test_statutory_fallback_keeps_its_distinct_estimate_provenance():
    data = pd.DataFrame([filing(published="")])
    assert panel.quarterly_panel(data).publication_date_source.item() == "estimate"
    assert panel.quarterly_panel_as_of(data, cutoff="2024-06-01T00:00:00", allow_estimated_publication=True).publication_date_source.item() == "estimate"


@pytest.mark.parametrize("pit", [False, True])
def test_public_quarter_and_ttm_operating_profit_and_cashflow(pit):
    # Independent numbers: Q2 CFO 18 - (-7) = 25; TTM after FY = 75 + 8 - (-7) = 90.
    xs = [filing(2024, 1, 11, ytd_operating_profit=0., ytd_cfo=-7.),
          filing(2024, 2, 12, ytd_operating_profit=40., ytd_cfo=18.),
          filing(2024, 4, 14, ytd_operating_profit=100., ytd_cfo=75.),
          filing(2025, 1, 15, ytd_operating_profit=4., ytd_cfo=8.)]
    frame = pd.DataFrame(xs)
    p = panel.quarterly_panel_as_of(frame, cutoff="2025-05-20T12:00:00") if pit else panel.quarterly_panel(frame)
    assert p.ytd_operating_profit.tolist() == [0., 40., 100., 4.]
    assert p.ytd_cfo.tolist() == [-7., 18., 75., 8.]
    assert p.q_operating_profit.iloc[:2].tolist() == [0., 40.]
    assert p.q_cfo.iloc[:2].tolist() == [-7., 25.]
    assert p.ttm_operating_profit.iloc[-2:].tolist() == [100., 104.]
    assert p.ttm_cfo.iloc[-2:].tolist() == [75., 90.]
    assert pd.isna(p.q_cfo.iloc[2])  # absent Q3 cannot silently become a half-year quarter


@pytest.mark.parametrize("changed", [
    {"comparison_scope": "ZZTEST:different"}, {"measurement_basis": "TRY:2024-03-31"},
    {"comparison_ref": None}, {"published": "15.08.2024"}, {"statement_type": "solo"},
    {"published": "10.06.2025 11:00:00"},
])
def test_optional_flows_do_not_cross_changed_scope_basis_or_late_publication(changed):
    q1 = filing(2024, 1, 21, ytd_operating_profit=20., ytd_cfo=-5., **changed)
    h1 = filing(2024, 2, 22, ytd_operating_profit=70., ytd_cfo=34.)
    p = panel.quarterly_panel(pd.DataFrame([q1, h1])).iloc[-1]
    assert (p.ytd_operating_profit, p.ytd_cfo) == (70., 34.)
    assert pd.isna(p.q_operating_profit) and pd.isna(p.q_cfo)


@pytest.mark.parametrize("income,cashflow,expect_income,expect_cashflow", [
    ("2024-01-01/2024-12-31", None, True, False),
    (None, "2024-01-01/2024-12-31", False, True),
    ("2024-07-01/2024-12-31", None, False, False),
    ("2024-01-01/2024-12-31", "2024-07-01/2024-12-31", True, False),
])
@pytest.mark.parametrize("pit", [False, True])
def test_fy_statement_evidence_wins_over_global_title_in_all_three_outputs(income, cashflow, expect_income, expect_cashflow, pit):
    fy = filing(2024, 4, 47, source="kap_legacy", ytd_cfo=41000., ytd_operating_profit=7000., ytd_revenue=150000.,
                fy_income_interval=income, fy_cashflow_interval=cashflow)
    r = pd.DataFrame([fy])
    p = (panel.quarterly_panel_as_of(r, cutoff="2025-04-01T12:00:00") if pit else panel.quarterly_panel(r)).iloc[0]
    for field, amount, ok in [("ytd_operating_profit", 7000., expect_income), ("ttm_operating_profit", 7000., expect_income),
                              ("ttm_revenue", 150000., expect_income), ("ytd_cfo", 41000., expect_cashflow), ("ttm_cfo", 41000., expect_cashflow)]:
        if ok:
            assert p[field] == amount
        else:
            assert pd.isna(p[field])


def test_legacy_title_dates_alone_are_not_fy_interval_evidence_on_saved_item_rows():
    fy = filing(2024, 4, 51, source="kap_legacy", ytd_cfo=41000., ytd_operating_profit=7000., ytd_revenue=150000.,
                comparison_ref=None, measurement_basis=None, comparison_scope=None)
    p = panel.quarterly_panel(pd.DataFrame([fy])).iloc[0]
    assert p[["ttm_revenue", "ytd_operating_profit", "ttm_operating_profit", "ytd_cfo", "ttm_cfo"]].isna().all()


def test_unproved_fy_cannot_be_used_indirectly_through_prior_fy_bridge():
    # An income FY + a documented global interval must not certify a cashflow FY.
    xs = [filing(2024, 1, 31, ytd_operating_profit=10., ytd_cfo=31.),
          filing(2024, 4, 34, source="kap_legacy", ytd_operating_profit=200., ytd_cfo=180.,
                 fy_income_interval="2024-01-01/2024-12-31", fy_cashflow_interval=None),
          filing(2025, 1, 35, ytd_operating_profit=7., ytd_cfo=3.)]
    p = panel.quarterly_panel(pd.DataFrame(xs))
    assert p.ttm_operating_profit.iloc[-1] == 197
    assert p.ttm_cfo.iloc[-2:].isna().all()


@pytest.mark.parametrize("empty", ["ytd_operating_profit", "ytd_cfo"])
def test_snapshot_scales_new_flows_without_filling_a_winning_vintage(empty):
    cut = "2024-09-12T13:30:00"
    prior = filing(2024, 1, 1, ytd_cfo=5., ytd_operating_profit=9.)
    old = filing(2024, 2, 2, ytd_cfo=20., ytd_operating_profit=90., published="01.09.2024 13:30:00")
    # All reported amounts on the revision, including assets, are in thousands:
    # the comparison is between two genuine 124 TL balances, not a K38 unit jump.
    new = filing(2024, 2, 3, total_assets=0.124, ytd_cfo=0.023, ytd_operating_profit=0.019, unit_to_tl=1000., published="12.09.2024 13:30:00")
    new[empty] = np.nan
    frame = pd.DataFrame([old, new, prior])
    p = panel.quarterly_panel_as_of(frame, cutoff=cut).iloc[-1]
    assert pd.isna(p[empty]) and pd.isna(p[empty.replace("ytd_", "q_")])
    other, expected_ytd, expected_q = ("cfo", 23., 18.) if empty.endswith("profit") else ("operating_profit", 19., 10.)
    assert (p["ytd_" + other], p["q_" + other]) == (expected_ytd, expected_q)
    earlier = panel.quarterly_panel_as_of(frame, cutoff="2024-09-12T13:29:59").iloc[-1]
    assert earlier[empty] == old[empty]


def test_old_standard_schema_without_a1_optional_fields_stays_usable():
    d = pd.DataFrame([filing()]).drop(columns=["ytd_cfo", "ytd_operating_profit"])
    assert panel.quarterly_panel(d)[["ytd_cfo", "q_cfo", "ttm_cfo", "ytd_operating_profit", "q_operating_profit", "ttm_operating_profit"]].isna().all().all()


@pytest.mark.parametrize("clock", [pd.Timestamp("2024-05-01T16:45:00+03:00").tz_convert("UTC"),
                                   np.datetime64("2024-05-01T16:45:00")])
def test_reusing_day_only_selection_cannot_drop_a_display_clocks_known_lower_bound(clock):
    # A typed display time is not a verified release, but it still vetoes a backdated ID mapping.
    original = pd.DataFrame([filing(published=clock)])
    day = panel.filings_as_of(original, cutoff="2024-05-02T00:00:00", allow_estimated_publication=True)
    for rows in (original, day):
        with pytest.raises(ValueError, match="contradict"):
            panel.filings_as_of(rows, {1: "2024-05-01T08:00:00"}, "2024-05-02T12:00:00")
        at = "2024-05-01T16:45:00"
        assert panel.filings_as_of(rows, {1: at}, at).publication_date_source.item() == "actual"


@pytest.mark.parametrize("value", [True, False, np.inf, -np.inf, 2 + 3j, np.datetime64("2024-01-02")])
def test_exported_standard_flow_cannot_turn_invalid_scalar_into_money(value):
    d = pd.DataFrame([filing(ytd_cfo=value)])
    with pytest.raises(ValueError, match="monetary|nonfinite"):
        panel.quarterly_panel(d)


def test_nullable_optional_flow_remains_missing_not_a_crash_or_zero():
    d = pd.DataFrame([filing(ytd_cfo=pd.NA, ytd_operating_profit="-7.5")])
    out = panel.quarterly_panel(d).iloc[0]
    assert pd.isna(out.ytd_cfo) and pd.isna(out.q_cfo)
    assert out.ytd_operating_profit == out.q_operating_profit == -7.5



@pytest.mark.parametrize("clock", ["01.05.2024 17:48", "2024-05-01T14:48Z"])
def test_roundtripping_a_real_source_minute_does_not_erase_its_intraday_lower_bound(clock):
    raw = pd.DataFrame([filing(published=clock)])
    snapshot = panel.filings_as_of(raw, cutoff="2024-05-02T00:00:00", allow_estimated_publication=True)
    assert snapshot.publication_date_source.item() == "estimate"
    for rows in (raw, snapshot):
        with pytest.raises(ValueError, match="contradict"):
            panel.filings_as_of(rows, {1: "2024-05-01T09:00:00"}, "2024-05-02T12:00:00")
        real = "2024-05-01T17:48:15"
        assert panel.filings_as_of(rows, {1: real}, real).publication_date_source.item() == "actual"
