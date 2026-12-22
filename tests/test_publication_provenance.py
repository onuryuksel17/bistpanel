"""Synthetic notification vintages; an estimated calendar day is not an exact release."""
import numpy as np
import pandas as pd
import pytest

from bistpanel import panel


def record(nid=41, **kwargs):
    return {**dict.fromkeys(panel.BALANCE + panel.FLOWS, np.nan), "code": "FAKE", "year": 2024, "quarter": 1,
            "source": "kap_html", "statement_type": "Solo", "notification_id": nid, "published": "",
            "total_assets": 70., "ytd_revenue": 20., "unit_to_tl": 1., **kwargs}


def test_descriptive_panel_labels_actual_and_statutory_dates_with_no_input_mutation():
    data = pd.DataFrame([record(code="A"), record(42, code="B", published="12.06.2024 18:00:00")])
    before = data.copy()
    result = panel.quarterly_panel(data).set_index("code")
    assert result.publication_date_source.to_dict() == {"A": "estimate", "B": "actual"}
    assert result.loc["A", "published"] == pd.Timestamp("2024-05-30") and pd.isna(result.loc["A", "published_at"])
    assert result.loc["B", "published_at"] == pd.Timestamp("2024-06-12T15:00:00Z")
    pd.testing.assert_frame_equal(data, before)


@pytest.mark.parametrize("allow", [False, True])
@pytest.mark.parametrize("mapping_day", ["2024-06-25T15:30:00.125Z", "2024-05-20T15:30:00.125Z"])
def test_actual_mapping_replaces_even_an_earlier_or_later_tagged_estimate(mapping_day, allow):
    data = pd.DataFrame([record(publication_date_source="estimate", published="30.05.2024 12:00:00",
                                published_at="2024-05-30T12:00:00+03:00")])
    t = pd.Timestamp(mapping_day)
    mapping = {"00041": t}
    assert panel.filings_as_of(data, mapping, t - pd.Timedelta(microseconds=1), allow_estimated_publication=allow).empty
    out = panel.quarterly_panel_as_of(data, mapping, t.tz_convert("Europe/Istanbul"), allow_estimated_publication=allow)
    assert out.q_revenue.item() == 20 and out.publication_date_source.item() == "actual" and out.published_at.item() == t
    assert panel.quarterly_panel(data, published_at=mapping).published_at.item() == t


@pytest.mark.parametrize("use_panel", [False, True])
def test_only_explicit_opt_in_allows_a_statutory_date_after_its_istanbul_day(use_panel):
    fn = panel.quarterly_panel_as_of if use_panel else panel.filings_as_of
    data = pd.DataFrame([record()])
    with pytest.raises(ValueError, match="timestamp"):
        fn(data, cutoff="2024-06-01T12:00:00+03:00")
    args = {"allow_estimated_publication": True}
    assert fn(data, cutoff="2024-05-30T23:59:59.999999+03:00", **args).empty
    out = fn(data, cutoff="2024-05-30T21:00:00Z", **args)
    assert out.publication_date_source.item() == "estimate" and len(out) == 1


def test_opted_in_estimate_cannot_be_promoted_to_actual_by_roundtripping():
    data = pd.DataFrame([record()])
    opted = panel.filings_as_of(data, {}, "2024-06-01T12:00:00", allow_estimated_publication=True)
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(opted, {}, "2024-07-01T12:00:00")
    assert panel.filings_as_of(opted, {41: "2024-06-25T20:00:00"}, "2024-06-24T23:59:59").empty


def test_actual_embedded_time_without_map_and_midnight_display_without_time_are_different():
    real = pd.DataFrame([record(published="12.06.2024 00:00:00")])
    assert panel.filings_as_of(real, cutoff="2024-06-11T21:00:00Z").publication_date_source.item() == "actual"
    ambiguous = pd.DataFrame([record(published=pd.Timestamp("2024-05-30"))])
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(ambiguous, cutoff="2024-05-30T12:00:00")


def test_date_only_evidence_never_opens_at_midnight_or_before_its_reported_day():
    data = pd.DataFrame([record(published="25.06.2024")])
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(data, {}, "2024-06-25T12:00:00")
    assert panel.filings_as_of(data, {}, "2024-06-25T23:59:59", allow_estimated_publication=True).empty
    assert panel.filings_as_of(data, {}, "2024-06-26T00:00:00", allow_estimated_publication=True).publication_date_source.item() == "date_only"
    with pytest.raises(ValueError, match="contradict"):
        panel.filings_as_of(data, {41: "2024-05-30T19:00:00"}, "2024-06-12T12:00:00")


@pytest.mark.parametrize("opt", ["false", "True", 1, None])
def test_non_boolean_opt_in_is_not_permission(opt):
    with pytest.raises((TypeError, ValueError), match="allow_estimated_publication"):
        panel.filings_as_of(pd.DataFrame([record()]), {}, "2024-06-29T12:00:00", allow_estimated_publication=opt)


def test_missing_real_date_for_historical_comparatives_is_not_estimated_from_the_prior_year():
    data = pd.DataFrame([record(source="kap_legacy_previous", year=2008)])
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(data, {}, "2008-06-02T12:00:00", allow_estimated_publication=True)
    assert pd.isna(panel.quarterly_panel(data).published.item())


def test_opt_in_does_not_allow_unknown_revision_order_even_at_different_actual_estimated_times():
    data = pd.DataFrame([record(41), record(42, published="12.06.2024 15:00:00", ytd_revenue=80.)])
    with pytest.raises(ValueError, match="revision|ambiguous"):
        panel.filings_as_of(data, {}, "2024-07-01T12:00:00", allow_estimated_publication=True)


def test_invalid_dates_labels_and_ambiguous_mapping_do_not_fall_back_to_estimates():
    with pytest.raises(ValueError, match="publication_date_source"):
        panel.filings_as_of(pd.DataFrame([record(publication_date_source="maybe")]), {}, "2024-07-01T12:00:00", allow_estimated_publication=True)
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(pd.DataFrame([record()]), {41: pd.NaT}, "2024-07-01T12:00:00", allow_estimated_publication=True)
    with pytest.raises(ValueError, match="ambiguous|conflicting"):
        panel.filings_as_of(pd.DataFrame([record()]), {41: "2024-06-10T11:00:00", "041": "2024-06-11T11:00:00"}, "2024-07-01T12:00:00")

def test_opted_in_dates_never_become_measurement_evidence_for_cross_filing_arithmetic():
    evidence = {"comparison_scope": "FAKE:unchanged-group", "comparison_ref": "synthetic#basis",
                "measurement_basis": "TRY:nominal", "period_start": "2024-01-01"}
    data = pd.DataFrame([record(41, period_end="2024-03-31", **evidence),
                         record(42, quarter=2, ytd_revenue=75., period_end="2024-06-30", **evidence)])
    cut = "2024-10-01T12:00:00"
    mixed = panel.quarterly_panel_as_of(data, {42: "2024-09-20T12:00:00"}, cut, allow_estimated_publication=True)
    assert mixed.publication_date_source.tolist() == ["estimate", "actual"]
    assert pd.isna(mixed.q_revenue.iloc[-1]) and pd.isna(mixed.published_at.iloc[0])
    actual = panel.quarterly_panel_as_of(data, {41: "2024-06-15T12:00:00", 42: "2024-09-20T12:00:00"}, cut)
    assert actual.q_revenue.tolist() == [20., 55.]


def test_user_marked_comparative_estimate_cannot_be_placed_in_the_original_prior_year():
    data = pd.DataFrame([record(source="kap_legacy_previous", year=2008, publication_date_source="estimate",
                                published="31.05.2008")])
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(data, {}, "2008-06-10T12:00:00", allow_estimated_publication=True)


@pytest.mark.parametrize("helper", [panel.filings_as_of, panel.quarterly_panel_as_of])
def test_timezone_on_a_calendar_day_never_creates_an_actual_midnight(helper):
    typed_day = pd.Timestamp("2024-06-25").tz_localize("Europe/Istanbul")
    df = pd.DataFrame([record(published=typed_day)])
    with pytest.raises(ValueError, match="timestamp"):
        helper(df, {}, "2024-06-25T10:00:00")
    assert helper(df, {}, "2024-06-25T23:59:59", allow_estimated_publication=True).empty
    # An explicitly clocked string or a verified timestamp column really can evidence midnight.
    for genuine in (df.assign(published="2024-06-25T00:00:00+03:00"), df.assign(published_at=typed_day)):
        assert helper(genuine, {}, "2024-06-24T21:00:00Z").publication_date_source.item() == "actual"


@pytest.mark.parametrize("helper", [panel.filings_as_of, panel.quarterly_panel_as_of])
def test_minute_precision_is_a_lower_bound_not_a_statutory_or_an_invented_second(helper):
    df = pd.DataFrame([record(published="25.06.2024 17:48")])
    with pytest.raises(ValueError, match="contradict"):
        helper(df, {41: "2024-06-25T09:00:00"}, "2024-06-25T10:00:00")
    with pytest.raises(ValueError, match="timestamp"):
        helper(df, {}, "2024-06-25T18:00:00")
    assert helper(df, {}, "2024-06-02T12:00:00", allow_estimated_publication=True).empty
    assert helper(df, {}, "2024-06-26T00:00:00", allow_estimated_publication=True).publication_date_source.item() == "estimate"
    assert helper(df, {41: "2024-06-25T17:48:46"}, "2024-06-25T17:48:46").publication_date_source.item() == "actual"


@pytest.mark.parametrize("helper", [panel.filings_as_of, panel.quarterly_panel_as_of])
def test_turkish_legacy_fractional_release_survives_earlier_mapping_and_utc(helper):
    df = pd.DataFrame([record(published="25.06.2024 17:48:13.125")])
    times = {41: "2024-06-25T09:00:00"}
    assert helper(df, times, "2024-06-25T14:48:13.124999Z").empty
    t = pd.Timestamp("2024-06-25T14:48:13.125Z")
    assert helper(df, times, t).published_at.item() == t
    assert helper(df, {}, "2024-05-31T12:00:00", allow_estimated_publication=True).empty


@pytest.mark.parametrize("helper", [panel.filings_as_of, panel.quarterly_panel_as_of])
def test_a_listed_release_before_the_period_end_is_no_evidence(helper):
    # A22/K49: disclosure lists contain typing errors. Such an entry is ignored, not trusted or approximated from.
    early, data = {41: "2024-02-15T12:00:00"}, pd.DataFrame([record()])
    with pytest.warns(UserWarning, match="precedes the end of its period"), pytest.raises(ValueError, match="missing actual publication"):
        helper(data, early, "2024-02-15T12:00:00")
    with pytest.warns(UserWarning, match="precedes"):
        assert helper(data, early, "2024-02-15T12:00:00", allow_estimated_publication=True).empty
        listed = helper(data, early, "2025-01-01T12:00:00", allow_estimated_publication=True)
    plain = helper(data, None, "2025-01-01T12:00:00", allow_estimated_publication=True)
    pd.testing.assert_frame_equal(listed, plain)


@pytest.mark.parametrize("helper", [panel.filings_as_of, panel.quarterly_panel_as_of])
@pytest.mark.parametrize("origin,target", [("UTC", "Europe/Istanbul"), ("Europe/Istanbul", "UTC"), ("UTC", "Asia/Tokyo")])
def test_tz_conversion_cannot_turn_a_display_day_into_proof_of_an_intraday_release(helper, origin, target):
    day = pd.Timestamp("2024-06-25").tz_localize(origin)
    for displayed in (day, day.tz_convert(target)):
        assert displayed.value == day.value
        data = pd.DataFrame([record(published=displayed)])
        with pytest.raises(ValueError, match="timestamp"):
            helper(data, {}, "2024-06-25T10:00:00+03:00")
        assert helper(data, {}, "2024-06-25T23:59:59+03:00", allow_estimated_publication=True).empty
        assert helper(data, {}, "2024-06-26T00:00:00+03:00", allow_estimated_publication=True).publication_date_source.item() == "date_only"
        actual = day  # Independent evidence for this same instant, including true civil midnight.
        assert helper(data.assign(published_at=actual), {}, actual).published_at.item() == actual
        assert helper(data, {41: actual}, actual).published_at.item() == actual

@pytest.mark.parametrize("helper", [panel.filings_as_of, panel.quarterly_panel_as_of])
@pytest.mark.parametrize("zone", ["Europe/Istanbul", "UTC"])
def test_untagged_typed_clock_can_veto_backdating_but_is_not_proof_of_release(helper, zone):
    clock = pd.Timestamp("2024-06-25T17:48:00+03:00").tz_convert(zone)
    data = pd.DataFrame([record(published=clock)])
    with pytest.raises(ValueError, match="timestamp"):
        helper(data, {}, "2024-06-25T19:00:00")
    with pytest.raises(ValueError, match="contradict"):
        helper(data, {41: "2024-06-25T09:00:00"}, "2024-06-25T10:00:00")
    assert helper(data, {41: clock}, clock).published_at.item() == clock
    # An explicitly labelled estimate must never veto an independently known actual release.
    approximate = data.assign(publication_date_source="estimate")
    assert helper(approximate, {41: "2024-06-25T09:00:00"}, "2024-06-25T10:00:00").publication_date_source.item() == "actual"
