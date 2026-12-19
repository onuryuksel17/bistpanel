from datetime import date

import pandas as pd
import pytest

from bistpanel.bulletin import apply_code_changes


def table(*rows):
    return pd.DataFrame(rows, columns=["code", "valid_from", "valid_to", "security_id"])


def test_code_history_preserves_input_through_chain_and_later_reuse():
    prices = pd.DataFrame({
        "code": ["OLD.E", "MID.E", "OLD.E", "LAST.E"],
        "date": pd.to_datetime(["2018-02-01", "2020-01-01", "2020-03-01", "2022-04-01"]),
        "close": [9, 10, 80, 11],
    }, index=[5, 4, 3, 1])
    periods = table(
        ("mid.e", "2020-01-01", "2021-02-01", "share-original"),
        ("OLD", "2018-01-01", "2020-01-01", "share-original"),
        ("LAST", "2021-02-01", None, "share-original"),
        ("old", "2020-03-01", None, "share-reused"),
    )
    original = prices.copy()
    result = apply_code_changes(prices, periods)
    pd.testing.assert_frame_equal(result[prices.columns], original)
    assert result.original_code.tolist() == original.code.tolist()
    assert result.security_id.tolist() == ["share-original", "share-original", "share-reused", "share-original"]
    assert result.match_valid_from.tolist() == list(pd.to_datetime(["2018-01-01", "2020-01-01", "2020-03-01", "2021-02-01"]))
    pd.testing.assert_frame_equal(prices, original)
    pd.testing.assert_frame_equal(
        apply_code_changes(prices, periods, as_of="2020-01-01"),
        result.iloc[:2],
    )
    # Equity-only input is now explicit: the legacy mixed-table call cannot quietly mix instruments.
    mixed = pd.concat([prices, prices.iloc[:1].assign(code="OLD.R")])
    with pytest.raises(ValueError, match="equity"):
        apply_code_changes(mixed, periods)


def test_do_not_merge_two_prices_for_one_day_or_accept_ambiguous_metadata():
    prices = pd.DataFrame({"code": ["aaaa.e", "AAAA.E"], "date": ["2020-02-03", "2020-02-03 16:00"]})
    periods = table(("AAAA", "2019-01-01", None, "s1"))
    with pytest.raises(ValueError, match=r"collision.*2020-02-03.*AAAA\.E"):
        apply_code_changes(prices, periods)
    with pytest.raises(ValueError, match="overlapping periods for code"):
        apply_code_changes(prices.iloc[:1], pd.concat([periods, periods.assign(security_id="s2")]))


@pytest.mark.parametrize("rows, field", [
    ((("AAAA.R", "2019-01-01", None, "s1"),), "equity"),
    ((("ßAAA.E", "2019-01-01", None, "s1"),), "equity"),  # not SSAAA.E
    ((("AAAA", None, None, "s1"),), "missing.*valid_from"),
    ((("AAAA", 20190101, None, "s1"),), "valid_from"),
    ((("AAAA", "2019-01-01", "NaT", "s1"),), "valid_to"),
    ((("AAAA", "2019-01-01", "2018-01-01", "s1"),), "interval"),
    ((("AAAA", "2019-01-01", None, "  "),), "security_id"),
    ((("AAAA", "2019-01-01", None, None),), "security_id"),
])
def test_invalid_reference_values_do_not_become_guessed_intervals(rows, field):
    prices = pd.DataFrame({"code": ["AAAA.E"], "date": ["2020-02-03"]})
    with pytest.raises(ValueError, match=field):
        apply_code_changes(prices, table(*rows))


def test_two_independent_same_day_renames_keep_both_share_lines():
    prices = pd.DataFrame({
        "code": ["BBB.E", "AAA.E", "DDD.E", "CCC.E"],
        "date": ["2020-02-03", "2020-01-31", "2020-02-03", "2020-01-31"],
    }, index=[7, 7, 9, 4])  # unsorted, nonunique caller index must be preserved
    periods = table(
        ("DDD", "2020-02-03", None, "s2"),
        ("AAA", "2019-01-01", "2020-02-03", "s1"),
        ("BBB", "2020-02-03", None, "s1"),
        ("CCC", "2019-01-01", "2020-02-03", "s2"),
    )
    result = apply_code_changes(prices, periods, as_of=date(2020, 2, 3))
    pd.testing.assert_frame_equal(result[prices.columns], prices)
    assert result.security_id.tolist() == ["s1", "s1", "s2", "s2"]


def test_tz_aware_timestamps_cannot_silently_shift_exchange_days():
    periods = table(("AAAA", "2019-01-01", None, "s1"))
    prices = pd.DataFrame({"code": ["AAAA.E"], "date": ["2020-02-03T22:00:00Z"]})
    with pytest.raises(ValueError, match=r"price date.*timezone-naive"):
        apply_code_changes(prices, periods)
    with pytest.raises(ValueError, match=r"as_of.*timezone-naive"):
        apply_code_changes(prices.assign(date="2020-02-03"), periods, as_of=pd.Timestamp("2020-02-03", tz="UTC"))


def test_empty_and_uncovered_cutoff_are_distinct():
    prices = pd.DataFrame({"code": ["AAAA.E"], "date": ["2020-02-03"]})
    empty = apply_code_changes(prices, table(), as_of="2020-02-02")
    assert empty.empty
    assert empty.columns.tolist() == ["code", "date", "original_code", "security_id", "match_valid_from"]
    with pytest.raises(ValueError, match=r"AAAA\.E.*2020-02-03.*1 uncovered"):
        apply_code_changes(prices, table())


def test_cutoff_does_not_validate_out_of_scope_new_episode_or_mutate_input():
    prices = pd.DataFrame({"code": ["AAAA.E", "FUT.R"], "date": ["2020-02-03", "2020-04-01"]})
    active = table(("AAAA", "2020-01-01", None, "s1"))
    bad_future = table(("FUT.R", "2020-04-01", "bad date", None))
    periods = pd.concat([active, bad_future])
    original = periods.copy()
    pd.testing.assert_frame_equal(
        apply_code_changes(prices, periods, as_of="2020-02-03"),
        apply_code_changes(prices.iloc[:1], active),
    )
    pd.testing.assert_frame_equal(periods, original)
    with pytest.raises(ValueError, match="period code"):
        apply_code_changes(prices, periods)


def test_refuse_to_overwrite_identity_columns():
    prices = pd.DataFrame({"code": ["AAAA.E"], "date": ["2020-02-03"], "security_id": ["prior-mapping"]})
    periods = table(("AAAA", "2019-01-01", None, "s1"))
    with pytest.raises(ValueError, match="identity columns already present"):
        apply_code_changes(prices, periods)


def test_per_symbol_search_agrees_with_independent_interval_scan():
    first = date(2020, 1, 1)
    slices = [
        ("AAA.E", 1, 6, "s1"), ("BBB.E", 6, 10, "s1"),
        ("BBB.E", 1, 5, "s2"), ("AAA.E", 9, 15, "s2"),
        ("AAA.E", 16, 24, "s3"), ("CCC.E", 24, 30, "s3"),
    ]
    days = {d: first.replace(day=d) for d in range(1, 31)}
    periods = table(*[(symbol, days[a], days[b], identity) for symbol, a, b, identity in reversed(slices)])
    quotes = [(symbol, days[d], d * 10.0) for symbol, a, b, _ in slices for d in range(a, b, 2)]
    prices = pd.DataFrame(quotes, columns=["code", "date", "close"]).sample(frac=1, random_state=92)
    cutoff = days[20]
    expected = []
    for row in prices.itertuples(index=False):
        if row.date <= cutoff:
            matches = [(identity, days[a]) for code, a, b, identity in slices if row.code == code and days[a] <= row.date < days[b]]
            assert len(matches) == 1
            expected.append(matches[0])

    actual = apply_code_changes(prices, periods, as_of=cutoff)
    assert list(zip(actual.security_id, actual.match_valid_from.dt.date)) == expected
    pd.testing.assert_frame_equal(actual[prices.columns], prices.loc[prices.date <= cutoff])
