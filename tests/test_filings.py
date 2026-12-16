"""Synthetic statements with separate release and revision times."""

from datetime import date, datetime

import pandas as pd
import pytest

from bistpanel import panel


@pytest.fixture
def filings():
    return pd.DataFrame({
        "code": ["TEST", "TEST", "OTHER"],
        "year": [2026] * 3,
        "quarter": [3] * 3,
        "statement_type": ["group"] * 3,
        "notification_id": [10, 20, 30],
        "paid_in_capital": [300, 100, 50],
        "cash": [5, None, 1],
    })


TIMES = {10: "2026-11-05 19:00:37", 20: "2026-12-09 18:42:36", 30: "2026-10-31 10:00:00"}


@pytest.mark.parametrize(("cutoff", "expected"), [
    ("2026-11-05 19:00:36", [30]),
    ("2026-11-20 12:00:00", [10, 30]),
    ("2026-12-09 18:00:00", [10, 30]),
    ("2026-12-09 18:42:36", [20, 30]),
    ("2026-12-09T15:42:36Z", [20, 30]),
])
def test_as_of_preserves_whole_rows(filings, cutoff, expected):
    before = filings.copy()
    selected = panel.filings_as_of(filings.iloc[::-1], TIMES, cutoff)
    assert sorted(selected.notification_id) == expected
    if 20 in expected:
        assert pd.isna(selected.loc[selected.notification_id == 20, "cash"].item())
    pd.testing.assert_frame_equal(filings, before)


def test_as_of_separates_classes_and_consolidation(filings):
    other = filings.iloc[[0]].assign(notification_id=40, statement_type="solo")
    rows = pd.concat([filings, other]).rename(columns={"code": "codes"})
    times = {**TIMES, 40: TIMES[10]}
    out = panel.filings_as_of(rows, times, "2026-12-10 00:00:00")
    assert sorted(out.notification_id) == [20, 30, 40]


def test_as_of_accepts_datetime_objects(filings):
    times = {nid: datetime.fromisoformat(t) for nid, t in TIMES.items()}
    out = panel.filings_as_of(filings, times, datetime(2026, 12, 9, 18, 0, 0))
    assert sorted(out.notification_id) == [10, 30]
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(filings, TIMES, date(2026, 12, 9))


def test_as_of_rejects_uncertain_history(filings):
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(filings, {10: TIMES[10]}, TIMES[20])
    with pytest.raises(ValueError, match="timestamp"):
        panel.filings_as_of(filings, {**TIMES, 20: "2026-12-09"}, TIMES[20])
    with pytest.raises(ValueError, match="ambiguous"):
        panel.filings_as_of(filings, {**TIMES, 10: TIMES[20]}, TIMES[20])


def test_as_of_passes_real_date_to_panel(html_statement):
    from bistpanel.kap import html, items

    lines = html.parse_bytes(html_statement, "TEST_123456_2026_3.xls")
    rows = items.from_html(lines)
    times = {123456: TIMES[10]}
    assert panel.filings_as_of(rows, times, "2026-11-05 19:00:36").empty
    visible = panel.filings_as_of(rows, times, TIMES[10])
    assert panel.quarterly_panel(visible).published.item() == pd.Timestamp("2026-11-05")
    assert rows.published.item() == ""
