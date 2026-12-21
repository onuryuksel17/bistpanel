"""A13: independent PIT acceptance tests with invented filing vintages and dates."""
import numpy as np
import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import items, legacy

from .conftest import xlsx_bytes


def record(nid, value=22., **kwargs):
    return {**dict.fromkeys(items.ITEMS, np.nan), "code": "FICT", "year": 2024, "quarter": 1,
            "statement_type": "Solo", "notification_id": nid, "source": "kap_html",
            "published": "", "unit_to_tl": 1.0, "total_assets": value, "ytd_revenue": value, **kwargs}


def df(*records):
    return pd.DataFrame(records)


def select(surface, d, mapping=None, cutoff="2024-08-01T19:00:00+03:00", **kwargs):
    return getattr(panel, surface)(d, mapping, cutoff, **kwargs)


SURFACES = ["filings_as_of", "quarterly_panel_as_of"]


def not_observable(surface, d, mapping, cutoff, **kwargs):
    # A behavioral oracle: refusing the filing is just as safe as an empty snapshot.
    try:
        visible = select(surface, d, mapping, cutoff, **kwargs)
    except ValueError:
        return
    assert visible.empty, f"{surface} exposed {visible.total_assets.tolist()} using {visible.publication_date_source.tolist()}"


@pytest.mark.parametrize("surface", SURFACES)
def test_partial_map_requires_an_explicit_opt_in_and_labels_each_filing(surface):
    d = df(record(201, 22., code="EARLY"), record(202, 65., code="NONE"))
    m = {201: "2024-05-10T15:20:00Z"}
    with pytest.raises(ValueError):
        select(surface, d, m)
    r = select(surface, d, m, allow_estimated_publication=True).set_index("code")
    assert r.publication_date_source.to_dict() == {"EARLY": "actual", "NONE": "estimate"}
    assert r.loc["EARLY", "published_at"] == pd.Timestamp("2024-05-10T18:20:00+03:00")
    assert r.loc["NONE", "total_assets"] == 65
    for cutoff, n in [("2024-05-30T20:59:59.999999Z", 1), ("2024-05-30T21:00:00Z", 2)]:
        assert len(select(surface, d, m, cutoff, allow_estimated_publication=True)) == n


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("time", ["2024-05-10T14:01:00.125Z", "2024-06-25T15:45:00.125Z"])
def test_precise_map_beats_either_earlier_or_later_statutory_estimate(surface, time):
    d = df(record(203, published="30.05.2024", publication_date_source="estimate"))
    exact = pd.Timestamp(time)
    m = {"0203": exact}
    for allow in (False, True):
        assert select(surface, d, m, exact - pd.Timedelta(microseconds=1), allow_estimated_publication=allow).empty
        r = select(surface, d, m, exact.tz_convert("Europe/Istanbul"), allow_estimated_publication=allow)
        assert r.published_at.item() == exact and r.publication_date_source.item() == "actual"


@pytest.mark.parametrize("surface", SURFACES)
def test_two_same_day_revisions_are_ordered_by_instants_not_notification_ids(surface):
    earlier = "2024-06-25T09:00:00+03:00"
    later = "2024-06-25T17:48:13.125+03:00"
    d = df(record(411, 97., published_at=later), record(809, 23., published_at=earlier))
    m = {411: "2024-06-25T08:00:00+03:00", 809: "2024-06-25T06:00:00Z"}
    assert select(surface, d, m, "2024-06-25T14:48:13.124999Z").total_assets.item() == 23
    assert select(surface, d, m, "2024-06-25T14:48:13.125Z").total_assets.item() == 97


@pytest.mark.parametrize("surface", SURFACES)
def test_opted_in_estimate_cannot_break_a_tie_or_become_a_verified_revision(surface):
    d = df(record(11, 17., published="02.06.2024 17:00:00"), record(12, 43.))
    with pytest.raises(ValueError):
        select(surface, d, {}, "2024-07-01T16:00:00Z", allow_estimated_publication=True)
    estimated = panel.filings_as_of(df(record(12, 43.)), {}, "2024-08-01T18:00:00", allow_estimated_publication=True)
    with pytest.raises(ValueError):
        select(surface, estimated, {}, "2024-08-01T18:00:00")


@pytest.mark.parametrize("surface", SURFACES)
def test_true_midnight_may_be_evidenced_by_an_explicit_exact_time(surface):
    explicit = "2024-06-25T00:00:00+03:00"
    d = df(record(204, 31., published="25.06.2024", published_at=explicit))
    assert select(surface, d, {}, "2024-06-24T20:59:59.999999Z").empty
    r = select(surface, d, {}, "2024-06-24T21:00:00Z")
    assert r.total_assets.item() == 31 and r.publication_date_source.item() == "actual"


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("day", ["25.06.2024", pd.to_datetime("25.06.2024", format="%d.%m.%Y")])
def test_pure_display_day_never_opens_an_intraday_snapshot_by_default(surface, day):
    not_observable(surface, df(record(215, 145., published=day)), {}, "2024-06-25T10:00:00+03:00")


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("tz", ["Europe/Istanbul", "UTC"])
def test_localizing_a_date_only_display_cannot_invent_a_midnight_actual_release(surface, tz):
    # Calendar day only, known future announcement at 17:48 is not provided.
    # tz_localize adds a time zone, not an observation of the release instant.
    local_day = pd.to_datetime("25.06.2024", format="%d.%m.%Y").tz_localize(tz)
    not_observable(surface, df(record(215, 145., published=local_day)), {}, "2024-06-25T10:00:00+03:00")


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("source_time", ["25.06.2024 17:48", "25.06.2024 17:48:13.125"])
def test_earlier_map_does_not_overwrite_a_later_visible_source_clock(surface, source_time):
    # Refusing an unsupported precision is fine; publishing 8h early is not.
    d = df(record(218, 145., published=source_time))
    not_observable(surface, d, {218: "2024-06-25T09:00:00+03:00"}, "2024-06-25T10:00:00+03:00")


@pytest.mark.parametrize("surface", SURFACES)
def test_estimate_opt_in_cannot_publish_before_a_later_date_in_the_file(surface):
    d = df(record(218, 145., published="25.06.2024 17:48"))
    not_observable(surface, d, {}, "2024-06-15T12:00:00+03:00", allow_estimated_publication=True)


@pytest.mark.parametrize("surface", SURFACES)
def test_minute_precision_really_can_come_from_the_legacy_reader(surface):
    rows = [["KURGU / FICT , 2024/3 Aylık [Solo] 25.06.2024 17:48"],
            ["Bilanço"], ["", "Cari Dönem", "Önceki Dönem"], ["Finansal Tablo Türü", "Solo", "Solo"],
            ["Raporlama Birimi", "TL", "TL"], ["TOPLAM VARLIKLAR", 145, 107]]
    raw = legacy.parse_bytes(xlsx_bytes(rows), "MT_FICT.xls")
    standard = items.from_legacy(raw, include_2008=False).assign(notification_id=218, unit_to_tl=1.0)
    assert standard.published.item() == "25.06.2024 17:48"
    not_observable(surface, standard, {218: "2024-06-25T09:00:00+03:00"}, "2024-06-25T10:00:00+03:00")


@pytest.mark.parametrize("surface", SURFACES)
def test_no_asof_surface_exposes_an_entire_quarter_before_it_ends(surface):
    # Explicit independent evidence: the March quarter cannot be known in February.
    d = df(record(221, 61., period_start="2024-01-01", period_end="2024-03-31"))
    not_observable(surface, d, {221: "2024-02-15T13:00:00+03:00"}, "2024-02-15T15:00:00+03:00")


@pytest.mark.parametrize("surface", SURFACES)
def test_verified_report_after_quarter_end_has_correct_timezone_and_amount(surface):
    d = df(record(221, 61., period_start="2024-01-01", period_end="2024-03-31"))
    r = select(surface, d, {221: "2024-05-15T13:00:00+03:00"}, "2024-05-15T10:00:00Z")
    assert r.published_at.item() == pd.Timestamp("2024-05-15T10:00:00Z") and r.total_assets.item() == 61
