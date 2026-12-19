"""Notification-level field origin examples; all entities, IDs and values are synthetic."""

from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from bistpanel import panel
from bistpanel.kap import items

FIRST = "2026-08-05 14:04:00"
AMENDMENT = "2026-09-10 15:36:05"
AT_AMENDMENT_UTC = "2026-09-10T12:36:05Z"
FUTURE = "2026-10-13 09:00:00"
TIMES = {101: FIRST, 102: AMENDMENT, 103: FUTURE}
FIELDS = ("ytd_revenue", "cash", "total_assets")
COLUMNS = [
    "code", "year", "quarter", "statement_type", "field", "value", "status",
    "selected_notification_id", "selected_published_at", "origin_notification_id", "origin_published_at",
    "selected_currency", "selected_unit_to_tl",
]


@pytest.fixture
def filings():
    return pd.DataFrame({
        "code": ["TEST", "TEST", "TEST"],
        "year": [2026, 2026, 2026],
        "quarter": [2, 2, 2],
        "statement_type": ["group", "group", "group"],
        "notification_id": [101, 102, 103],
        "ytd_revenue": [120, 135, 200],
        "cash": [24.0, np.nan, 999.0],
        "currency": ["TRY", "TRY", "USD"],
        "unit_to_tl": [1000, 1000, 1],
    })


def test_whole_selected_filing_and_actual_field_origin_are_distinct(filings):
    snapshot_before = filings.copy(deep=True)
    original = panel.filing_field_provenance(filings.iloc[::-1], TIMES, "2026-09-10 15:36:04", fields=FIELDS)
    assert original.columns.tolist() == COLUMNS
    assert original.field.tolist() == list(FIELDS)
    assert original.selected_notification_id.tolist() == [101, 101, 101]
    assert original.status.tolist() == ["reported", "reported", "missing"]
    assert original.value.iloc[:2].tolist() == [120, 24]
    assert original.origin_notification_id.iloc[:2].tolist() == [101, 101]
    assert pd.isna(original.origin_notification_id.iloc[2])
    assert pd.isna(original.origin_published_at.iloc[2])

    amended = panel.filing_field_provenance(filings, TIMES, AT_AMENDMENT_UTC, fields=FIELDS)
    assert amended.selected_notification_id.tolist() == [102, 102, 102]
    published = pd.Timestamp(AMENDMENT, tz="Europe/Istanbul")
    assert amended.selected_published_at.tolist() == [published, published, published]
    assert amended.status.tolist() == ["reported", "missing", "missing"]
    assert amended.value.iloc[0] == 135
    assert amended.origin_notification_id.iloc[0] == 102
    assert amended.origin_published_at.iloc[0] == published
    assert amended[["value", "origin_notification_id", "origin_published_at"]].iloc[1:].isna().all().all()
    assert amended.selected_currency.tolist() == ["TRY"] * 3 and amended.selected_unit_to_tl.tolist() == [1000] * 3
    pd.testing.assert_frame_equal(filings, snapshot_before)


def test_future_amounts_conflicts_and_units_are_not_allowed_into_snapshot(filings):
    expected = panel.filing_field_provenance(filings.iloc[:2], TIMES, AMENDMENT, fields=FIELDS)
    changed = filings.assign(method=["reported", "reported", "conflict"])
    changed["cash"] = changed.cash.astype(object)
    changed.loc[2, "cash"] = "unusable future payload"
    observed = panel.filing_field_provenance(changed, TIMES, AMENDMENT, fields=FIELDS)
    pd.testing.assert_frame_equal(observed, expected)
    with pytest.raises(ValueError, match="conflict.*103"):
        panel.filing_field_provenance(changed, TIMES, FUTURE, fields=FIELDS)


def test_company_period_scope_currency_and_units_are_never_borrowed(filings):
    main = filings.iloc[:2].copy()
    main.loc[1, "currency"] = "USD"
    main.loc[1, "unit_to_tl"] = np.nan
    other = pd.DataFrame({
        "code": ["TEST", "OTHER", "TEST"],
        "year": [2026] * 3,
        "quarter": [2, 2, 1],
        "statement_type": ["solo", "group", "group"],
        "notification_id": [201, 202, 203],
        "cash": [5.0, 7.0, 9.0],
        "currency": ["USD", "USD", "USD"],
        "unit_to_tl": [1, 1, 1],
    })
    times = {**TIMES, 201: AMENDMENT, 202: AMENDMENT, 203: AMENDMENT}
    result = panel.filing_field_provenance(pd.concat([main, other]), times, AMENDMENT, fields=["cash"])
    by_filing = result.set_index("selected_notification_id")
    assert by_filing.loc[[201, 202, 203], "value"].tolist() == [5.0, 7.0, 9.0]
    assert by_filing.loc[[201, 202, 203], "origin_notification_id"].tolist() == [201, 202, 203]
    selected = by_filing.loc[102]
    assert selected.status == "missing" and pd.isna(selected.origin_notification_id)
    assert selected.selected_currency == "USD" and pd.isna(selected.selected_unit_to_tl)


def test_unknown_identity_labels_and_missing_evidence_do_not_become_inferred_metadata(filings):
    data = filings.iloc[[0]].drop(columns=["currency", "unit_to_tl"]).assign(statement_type=pd.NA, cash=0.0)
    result = panel.filing_field_provenance(data, TIMES, FIRST, fields=["cash"]).iloc[0]
    assert pd.isna(result.statement_type)
    assert pd.isna(result.selected_currency) and pd.isna(result.selected_unit_to_tl)
    assert result.value == 0.0 and result.status == "reported"
    assert result.origin_notification_id == result.selected_notification_id == 101


def test_reported_revenue_keeps_company_key_and_rejects_conflicting_selected_filing():
    # Use the filing-level revenue extractor to create its actual conflict marker.
    long = pd.DataFrame({
        "codes": ["TEST"] * 3, "year": [2026] * 3, "quarter": [2] * 3,
        "statement_type": ["group"] * 3, "notification_id": [101, 102, 102],
        "section": ["income"] * 3, "label": ["Hasılat"] * 3,
        "current": [80.0, 82.0, 83.0], "current_3m": [40.0, 42.0, 43.0],
    })
    data = items.reported_revenue(long)
    result = panel.filing_field_provenance(data, TIMES, FIRST, fields=["q_revenue"])
    assert result.columns[0] == "codes"
    assert result.value.item() == 40.0 and result.origin_notification_id.item() == 101
    with pytest.raises(ValueError, match="conflict.*102"):
        panel.filing_field_provenance(data, TIMES, AMENDMENT, fields=["q_revenue"])


@pytest.mark.parametrize("cutoff_times", [{101: FIRST, 102: AMENDMENT}, {**TIMES, 103: "2026-10-13"}])
def test_all_provided_notifications_require_real_timestamps(filings, cutoff_times):
    with pytest.raises(ValueError, match="timestamp"):
        panel.filing_field_provenance(filings, cutoff_times, AMENDMENT, fields=["cash"])


def test_distinct_visible_notifications_tied_to_the_second_are_ambiguous(filings):
    with pytest.raises(ValueError, match="ambiguous"):
        panel.filing_field_provenance(filings, {**TIMES, 101: AT_AMENDMENT_UTC}, AMENDMENT, fields=["cash"])


def test_duplicate_rows_and_duplicate_columns_are_not_ambiguous_provenance(filings):
    duplicate = pd.concat([filings, filings.iloc[[1]].assign(cash=42)])
    with pytest.raises(ValueError, match="ambiguous"):
        panel.filing_field_provenance(duplicate, TIMES, AMENDMENT, fields=["cash"])
    same_col = pd.concat([filings, filings[["cash"]]], axis=1)
    with pytest.raises(ValueError, match="duplicate.*column"):
        panel.filing_field_provenance(same_col, TIMES, AMENDMENT, fields=["cash"])


@pytest.mark.parametrize("fields", ["cash", None, {"cash"}, (), ("cash", "cash"), ("currency",)])
def test_fields_are_an_explicit_unique_sequence_of_financial_items(filings, fields):
    with pytest.raises(ValueError, match="fields"):
        panel.filing_field_provenance(filings, TIMES, AMENDMENT, fields=fields)


@pytest.mark.parametrize("bad", [np.inf, -np.inf, "41", True, 4 + 1j])
def test_invalid_reported_amount_does_not_become_field_provenance(filings, bad):
    invalid = filings.iloc[[1]].assign(cash=bad)
    with pytest.raises(ValueError, match=r"cash.*102"):
        panel.filing_field_provenance(invalid, TIMES, AMENDMENT, fields=["cash"])


def test_selected_output_retains_exact_input_values_and_no_currency_conversion(filings):
    exact = 2**53 + 17
    third = Decimal("1.234567890123456789")
    data = filings.iloc[[0]].assign(notification_id=exact, ytd_revenue=exact, cash=third)
    out = panel.filing_field_provenance(data, {exact: FIRST}, FIRST, fields=FIELDS)
    assert out.value.iloc[0] == exact and out.value.iloc[1] == third
    assert out.origin_notification_id.iloc[0] == exact
    assert out.selected_notification_id.iloc[2] == exact and pd.isna(out.origin_notification_id.iloc[2])


def test_no_visible_filings_yields_only_declared_output_columns(filings):
    result = panel.filing_field_provenance(filings, TIMES, "2026-08-05 14:03:59", fields=FIELDS)
    assert result.empty and result.columns.tolist() == COLUMNS
    empty = panel.filing_field_provenance(filings.iloc[:0], {}, FIRST, fields=FIELDS)
    assert empty.empty and empty.columns.tolist() == COLUMNS
