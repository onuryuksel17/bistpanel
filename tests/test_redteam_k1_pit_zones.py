"""A13 supplement: changing timezone displays cannot add publication-time evidence."""
import pandas as pd
import pytest

from .test_redteam_k1_pit import SURFACES, df, not_observable, record, select


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize(("source_zone", "view_zone"), [
    ("UTC", "Europe/Istanbul"), ("Europe/Istanbul", "UTC"),
])
def test_display_zone_alone_cannot_promote_a_calendar_day_to_an_actual_release(surface, source_zone, view_zone):
    # The input observations are dates only; localize/convert is not another observation.
    day = pd.to_datetime("25.06.2024", format="%d.%m.%Y").tz_localize(source_zone)
    other = day.tz_convert(view_zone)
    assert day.value == other.value
    cut = "2024-06-25T10:00:00+03:00"
    for value in (day, other):
        not_observable(surface, df(record(215, 145., published=value)), {}, cut)
        # Conversely, an external exact timestamp really is evidence, including at midnight.
        confirmed = select(surface, df(record(215, 145., published="")), {215: value.isoformat()}, cut)
        assert confirmed.published_at.item() == value and confirmed.publication_date_source.item() == "actual"
