"""Synthetic inputs: no filing, real ratio or remote lookup is used."""
from datetime import date
from decimal import Decimal

import pytest

from bistpanel.mergers import Merger, NoMergerRowsError, load_mergers

HEADER = "target,acquirer,ratio,effective_date,source_url"
# This URL shape is exercised as a string; it is not evidence about any filing.
SRC = "https://www.kap.org.tr/tr/Bildirim/999999999991"


def event(target="OLDAA", acquirer="NEWAA", ratio="0.123400000000000000001",
          day="2024-02-29", url=SRC):
    return ",".join((target, acquirer, ratio, day, url))


def file(tmp_path, *lines):
    path = tmp_path / "synthetic.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return path


def test_local_source_preserves_direction_precision_and_share_codes(tmp_path):
    path = file(tmp_path, HEADER, event(), event(target="OLDBB", ratio="2.50"))
    assert load_mergers(path) == (
        Merger("OLDAA", "NEWAA", Decimal("0.123400000000000000001"), date(2024, 2, 29), SRC),
        Merger("OLDBB", "NEWAA", Decimal("2.50"), date(2024, 2, 29), SRC),
    )


def test_packaged_template_never_implies_zero_mergers():
    with pytest.raises(NoMergerRowsError, match="no merger rows"):
        load_mergers()


def test_header_only_input_is_not_verified_coverage(tmp_path):
    with pytest.raises(NoMergerRowsError, match="no merger rows"):
        load_mergers(file(tmp_path, HEADER))


@pytest.mark.parametrize("bad", [
    event(ratio="0"), event(ratio="NaN"), event(ratio="1e2"), event(ratio="-1"),
    event(ratio="Infinity"), event(ratio="1,25"), event(target="oldaa"), event(acquirer="OLDAA"),
    event(day="2023-02-29"), event(day="2024-2-29"), event(day="20240229"), event(day=""),
    event(url="https://www.kap.org.tr.example.com/tr/Bildirim/7"), event(url="https://www.kap.org.tr"),
    event(url="https://www.kap.org.tr/tr/Bildirim/0"), event(url="http://www.kap.org.tr/tr/Bildirim/7"),
    event() + ",unexpected", "", '"unterminated',
])
def test_bad_row_never_returns_partial_data(tmp_path, bad):
    with pytest.raises(ValueError, match="line 3"):
        load_mergers(file(tmp_path, HEADER, event(), bad))


@pytest.mark.parametrize("conflict", [event(), event(acquirer="OTHER"), event(ratio="2")])
def test_duplicate_or_conflicting_target_date_is_not_last_write_wins(tmp_path, conflict):
    with pytest.raises(ValueError, match="duplicate or conflicting"):
        load_mergers(file(tmp_path, HEADER, event(), conflict))


def test_same_code_can_recur_in_a_different_historical_period(tmp_path):
    rows = load_mergers(file(tmp_path, HEADER, event(), event(day="2050-12-31", acquirer="OTHER")))
    assert rows[0].target == rows[1].target
    assert rows[0].acquirer != rows[1].acquirer


def test_header_checked_even_if_empty(tmp_path):
    with pytest.raises(ValueError, match="header"):
        load_mergers(file(tmp_path, "acquirer,target,ratio,effective_date,source_url"))
