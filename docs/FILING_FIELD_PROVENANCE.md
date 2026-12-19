# Trace a financial field to the visible filing

`panel.filing_field_provenance` is an opt-in diagnostic. It uses the same whole-notification
selection as `panel.filings_as_of`, not the per-column fallback of the ordinary quarterly panel.
It cannot recover the original provenance of a field already merged or calculated upstream.
Supply one unmerged filing row per company, fiscal period, statement scope and notification,
from `kap.items.from_html`, `kap.items.reported_revenue` or a compatible source.

## Synthetic example

```python
import pandas as pd

from bistpanel import panel

filings = pd.DataFrame({
    "code": ["TEST", "TEST"],
    "year": [2026, 2026],
    "quarter": [2, 2],
    "statement_type": ["group", "group"],
    "notification_id": [101, 102],
    "cash": [24.0, None],
    "ytd_revenue": [120, 135],
})
published = {101: "2026-08-05 14:04:00", 102: "2026-09-10 15:36:05"}
result = panel.filing_field_provenance(
    filings, published, "2026-09-10 15:36:05", fields=["cash", "ytd_revenue"],
).set_index("field")

assert result.loc["cash", "selected_notification_id"] == 102
assert result.loc["cash", "status"] == "missing"
assert pd.isna(result.loc["cash", "origin_notification_id"])
assert result.loc["ytd_revenue", "origin_notification_id"] == 102
```

Before the amendment was visible, filing 101 reported cash of 24. At the inclusive cutoff
above, 102 is the filing examined for both fields. It omits cash. The diagnostic records
that omission, not a hybrid of 102 revenue and 101 cash. A real zero is `reported`. A
requested standard field absent from the input entirely is also shown as `missing` for
each selected filing. No visible filing means no rows.

## Read the output

- `code` (or `codes`), `year`, `quarter` and `statement_type` identify the input's
  grouping. Consolidated and stand-alone scopes stay separate. A missing scope is
  not assigned one.
- `field`, `value` and `status` describe the requested standard item. Pass an ordered
  list or tuple of unique `kap.items.ITEMS` keys, or include `q_revenue` for the
  filing-level `reported_revenue` view. Values are returned as supplied, without
  rounding, differencing, calculating TTM, or applying units.
- `selected_notification_id` and `selected_published_at` identify the whole filing
  reviewed for every field in its row, including missing values.
  `origin_notification_id` and `origin_published_at` are set only for a present value.
- `selected_currency` and `selected_unit_to_tl` copy optional metadata from the same
  selected filing. They do not verify currency or certify a unit conversion; missing
  metadata stays missing. Use [the separate unit-aware API](AS_OF_UNITS.md) for a
  quarterly snapshot only when the necessary evidence is available.

Use actual publication timestamps with seconds for **every** supplied notification.
Naive timestamps are Istanbul local time. An unseen amendment's financial cells
do not enter an earlier snapshot. Missing timestamps, a tie at the latest visible
publication time, and a selected filing marked `method="conflict"` raise errors.
This diagnostic does not adjudicate conflicting information or fill absent fields
from an earlier notification, even when the supplied scope, currency and units match.
It does not change `filings_as_of`, `quarterly_panel_as_of` or `quarterly_panel`.
