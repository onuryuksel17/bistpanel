# Reading local KAP corporate-action disclosures

`bistpanel.kap.actions` reads **one caller-supplied, already rendered Turkish HTML announcement** for one named listed code and share ISIN. It never visits KAP, fetches attachments, parses free text or extracts PDF tables. Inspect the official page and verify that your use is permitted independently. No announcement files or real event rows are bundled.

## From a local HTML save to the 0.4 engine

```python
from decimal import Decimal

from bistpanel.actions import adjust_firm
from bistpanel.kap.actions import CapitalBasis, read_action_html, to_adjust_firm

# Synthetic identifiers and amounts for illustration; never infer identities from tickers.
rows = read_action_html(
    "example-rights.html", kap_id="90000001", code="EXMPL",
    isin="TR0000000001", security_id="SEC:fixture",
)
# After human reconciliation of the source, class, unit, current version and coverage:
kwargs = to_adjust_firm(
    rows, code="EXMPL", security_id="SEC:fixture",
    nominal_tl_per_share=Decimal("1"), items=items,
    capital_bases={("90000001", "2020-02-20"):
                   CapitalBasis(2020, 1, Decimal("100"), Decimal("150"))},
)
daily, log = adjust_firm(prices, items, **kwargs)
```

- **Identity:** require the corroborating official PDF or canonical URL embedded in the HTML, the selected code and matching ISIN. A local filename is not a reference. This consistency check does **not** authenticate a saved file. Check the source online manually. Preserve the verified stable identity across ticker reuse. Only the named listed class is returned. For files lacking a stable internal ID the adapter needs one consistent share ISIN for the supplied history. Arbitrarily relabeling a ticker as a stable ID is not verification.
- **Cash:** gross TRY for 1 TL nominal (not net, percent, or aggregate), separately for each installment; final ex-date only. The adapter assumes a verified one-lira nominal unit per priced share. Proposals, simultaneous share distributions, missing dates, overlapping installments and malformed amounts do not become cash. Never read settlement/registration dates as the ex-date. A date table with explicit share groups is matched by code and ISIN before installment; contradictory named classes or unknown calendar columns require review. A declared gross total for the selected class must be unique and match its installments exactly in decimal TRY. Do not add per-share amounts across classes: an unallocated gross per-share total is held, not allocated. The caller must reconcile the entire ordinary cash schedule for the security and analysis horizon before passing `verified_complete_dividends=True`; a positive row does not prove completeness.
- **Capital:** the stored ratio is new shares per existing share, **not** total shares after issue. Rights use the actual TL subscription price; bonus subscriptions cost zero. A human must establish the registered reporting period independently. The adapter compares the official ratio with the two adjacent paid-in-capital observations used by the engine; it does not derive a registration quarter from the ex-date. Supply the same one-security `items` table to both calls. The adapter refuses inconsistent code, security ID or ISIN in available columns or named index levels. For legacy tables with no comparable stable identifier, verify the source and entire historical identity yourself; only then pass `verified_legacy_items=True`. This cannot override an actual mismatch. Independently verify that the prices passed to the engine have the same identity; the adapter does not inspect them. Nonstandard allotments, cancellations, different output classes, multiple capital events in one reporting quarter and multi-leg changes are not inferred. A bonus uses the declared total or, if blank, a single positive recognized source rate. When a total and components are present their sum must agree within 0.0001 percentage points; components are not added on top of that total. Unknown rate columns and combined capital reductions require review. Only simple numbered parenthetical footnotes on headers are recognized. Several separate notices for one event (including non-correction updates) require manual reconciliation.
- **Same-day cash + capital:** an independently confirmed pre-action cash amount is required in addition to eligibility of each row; list the cash evidence keys in `prior_cash_on_stacked_dates=frozenset({(kap_id, ex_date)})`. Otherwise conversion fails. A capital-only schedule returns `dividends=None`, not an assurance that there were no dividends.
- **Revisions:** a positive correction flag is always held as `revised`, including in a conflict with another flag. A reason describing administrative date or ISIN entry never reclassifies the row. A positive found in a merged, nested, compact or extended metadata row is still held; an unsupported layout cannot establish a negative. Only one explicit negative flag in a standard two-cell row can pass; a missing, unknown or duplicate-negative flag, date, rate, currency or identity conflict is held as `ambiguous`. Unsupported document types or missing identification evidence raise. Only `ok` rows for the single verified share may be converted. `ok` means structurally complete, not externally audited. No automatic latest-notification selection or public data-rights decision is made.
- **Output:** the ten canonical event fields are followed by `share_isin`, `installment`, `reason`, `is_correction_flag`, and `correction_reason` diagnostics. The private flag is normalized to `Evet` (any explicit yes), `Hayır` (one explicit no), or an empty string. Correction reasons retain the visible text with whitespace normalized; distinct repeated values are preserved on separate lines. If the private flag column is present, the adapter rejects any value other than `Hayır`, even if `status` was edited to `ok`. The canonical CSV has none of these diagnostic fields. Retain all diagnostics only in local review. Check that **every** row is independently reconciled and marked `ok` before projecting the exact `COLUMNS` for a canonical table. Do not publish the local review frame or release a held row by dropping its diagnostics. Correction/amendment chronology and when information first became available still require local review before any point-in-time research use. The code does not promise exact coverage across KAP template eras or filings without explicit final dates.

## Implementation verification and remaining gate

Synthetic tests build structured HTML in memory and on the test machine, then call the real price adjustment engine. Manual examples of form structure (not redistributed, not C2): [multiple cash share groups](https://www.kap.org.tr/tr/Bildirim/1413054), [installments](https://www.kap.org.tr/tr/Bildirim/1413026), [rights correction](https://www.kap.org.tr/tr/Bildirim/1393850), [bonus issue](https://www.kap.org.tr/tr/Bildirim/1400761). A local Claude Code reviewer must reconcile at least five legitimately held notifications, their revisions, amounts, dates, and identity against primary evidence before merging. A public registry or notice-body retention requires independently established rights; do not treat a public URL as permission.
