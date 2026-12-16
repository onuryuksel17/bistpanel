import pandas as pd
import pytest

from bistpanel.bulletin import apply_code_changes


def test_code_history_preserves_dates_classes_and_reuse():
    prices = pd.DataFrame({
        "code": ["OLD.E", "MID.E", "OLD.E", "OLD.R", "LAST.E"],
        "date": pd.to_datetime(["2018-02-01", "2020-01-01", "2020-03-01", "2018-02-01", "2022-04-01"]),
        "close": [9, 10, 80, 2, 11],
    }, index=[5, 4, 3, 2, 1])
    changes = pd.DataFrame({
        "old_code": ["MID", "OLD.E"], "new_code": ["LAST", "MID.E"],
        "effective_date": ["2021-02-01", "2020-01-01"],
    })
    original = prices.copy()
    result = apply_code_changes(prices, changes)
    assert result.code.tolist() == ["LAST.E", "LAST.E", "OLD.E", "OLD.R", "LAST.E"]
    assert result.original_code.tolist() == prices.code.tolist()
    assert result.close.equals(prices.close)
    pd.testing.assert_frame_equal(prices, original)
    past = apply_code_changes(prices, changes, as_of="2020-01-01")
    assert past.code.tolist() == ["MID.E", "MID.E", "OLD.R"]


def test_do_not_merge_two_prices_for_one_day():
    prices = pd.DataFrame({"code": ["AAAA.E", "BBBB.E"], "date": ["2020-02-03"] * 2})
    changes = pd.DataFrame({"old_code": ["AAAA"], "new_code": ["BBBB"], "effective_date": ["2021-02-01"]})
    with pytest.raises(ValueError, match="collision"):
        apply_code_changes(prices, changes)
    with pytest.raises(ValueError, match="ambiguous"):
        apply_code_changes(prices, pd.concat([changes, changes.assign(new_code="CCCC")]))


def test_invalid_dates_and_instrument_types():
    prices = pd.DataFrame({"code": ["AAAA.E"], "date": ["2020-02-03"]})
    changes = pd.DataFrame({"old_code": ["AAAA"], "new_code": ["BBBB.R"], "effective_date": ["2021-02-01"]})
    with pytest.raises(ValueError, match="equity"):
        apply_code_changes(prices, changes)
    with pytest.raises(ValueError, match="missing"):
        apply_code_changes(prices, changes.assign(effective_date=None))
