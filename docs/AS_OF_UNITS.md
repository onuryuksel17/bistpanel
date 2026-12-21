# Whole quarterly filings, verified comparisons and one-cutoff snapshots

`quarterly_panel(items)` and the `panel` CLI select one entire standard-item row per company and calendar quarter. A missing value in the winner stays missing; an older filing, a different consolidation scope or a previous-period column cannot fill it. A quarter without reported assets does not appear in the output.

A unique original filing takes priority over a prior-period comparison for the same known scope. Among competing originals, supply their actual, distinct publication timestamps and filing identities. A tie, a missing timestamp/identity, unknown source priority or conflicting scopes raises `ValueError`; file order, notification-ID size and statutory dates do not select a winner. In a single unambiguous row, an estimated publication date may still be displayed; it is **not** evidence for an arithmetic comparison or a trading date. A prior-period value in a legacy 2009 original is dated by **that original's** publication, not the earlier period's legal deadline. Old comparison rows that lost that timestamp stay undated.

## Direct values versus cross-filing arithmetic

The default preserves reported balance-sheet amounts, Q1 YTD and an annual FY directly. An unambiguous HTML three-month revenue (including an explicitly reported zero) also survives when the underlying source row has an actual local TL unit and a dated current-three-month header matching that exact calendar quarter. Older long tables without those dates cannot provide that proof. Contradictory Q1 YTD and reported Q1 values are held out. When `fix_units=True` is **explicitly** requested, the historic median-based scaling heuristic runs on selected rows only. It is not point-in-time verification. The default/CLI does not infer scale from later paid-in capital.

A reporting scale of one TL or a thousand TL says nothing about purchasing power or the reporting perimeter. Cross-filing differences, four-quarter sums, the fallback `YTD + prior FY - prior comparable YTD`, and balance-sheet working-capital differences require all of the following on **each original standard-item row**:

| Input | Evidence the caller must verify in that filing |
| --- | --- |
| `period_start`, `period_end` | Exact ISO `YYYY-MM-DD` dates stated for the YTD flow: 1 January through the stated calendar quarter-end. Non-calendar fiscal years and irregular periods are not supported by this maintenance guard. |
| `statement_type`, `comparison_scope` | Use the same recognized consolidated/standalone label and an explicit stable identifier for the actual reporting perimeter (e.g. `FICTION:group-perimeter-A`). A generic label alone is not evidence that the entities and comparative restatements cover the same scope. |
| `measurement_basis` | Exactly `TRY:nominal` **only if independently documented**, or `TRY:YYYY-MM-DD` for amounts expressed in purchasing power of that specific date. All operands must have the same basis. A currency, filing date, reporting year, or `unit_to_tl` alone never supplies it. |
| `comparison_ref` | Per-filing, nonempty `document#locator` for the period, perimeter and measurement evidence (e.g. `fiction-77#note-2`). This reference belongs to the original row; it is not an instruction to fetch a file or a Boolean override. |
| Actual publication | `published_at` with seconds and timezone, or the standard item's original `published` in `DD.MM.YYYY HH:MM:SS` (Istanbul). Every operand and its cited evidence must have been available by the target filing's actual release. A purchasing-power date cannot be later than the supplying filing's release. |

Neither the package nor the reference string authenticates a filing or retroactively makes evidence public. Do not paste a common marker on old rows, derive scope/basis from their name, copy metadata from a newer report into an old filing, or retroactively rebase a reported value. Supply a genuinely new, dated revision instead. A March-based Q1 amount of 100 and June-based H1 of 260 do not establish Q2. A separate Q1 revision of 120 *on the June basis*, documented by the H1 release, permits `260 − 120 = 140`. A Q1 revision first published later does not enter that H1 calculation.

Without this optional evidence, old standard-item tables can still supply direct values but cross-filing results are missing, not assumed nominal or zero. Both TTM routes require matching periods, scope, basis and temporal availability; a missing prior FY is not replaced by an older FY. Parent and total income are never switched between operands of one sum. A missing dividend, financing, or working-capital component is not silently replaced with zero to enable a derived value. Default panel output columns stay the same. The optional evidence columns are inputs, not new factors or a rebasing engine.

## Snapshot at an actual cutoff

```python
from bistpanel import panel

# Synthetic example. Do not scale already-normalized TL twice.
filings = standard_items.copy()
filings["unit_to_tl"] = 1.0  # only after independently verifying these are TL amounts
snapshot = panel.quarterly_panel_as_of(
    filings, verified_publication_times, "2026-06-12T18:42:36+03:00"
)
```

Provide all original and amended standard rows with `code`, `year`, `quarter`, `statement_type`, and `notification_id`, plus the actual timestamp for **every** supplied notification. Naive times mean Istanbul local time; the cutoff is inclusive. A missing time, tied latest releases, mixed or unknown selected scope, invalid selected units or nonfinite converted amounts fail explicitly. For filings visible at that instant, the helper selects whole rows *before* normalizing selected monetary items using an explicit positive finite `unit_to_tl` (e.g. 1 or 1,000). Preserve immutable source rows; future or superseded unit or basis evidence is not used in their place.

This returns one snapshot at that cutoff, **not** a sequence of historically tradable vintages. Keep the original filings or examine `filings_as_of` for exact identities and timestamps; the output `published` remains date-only. Neither an old raw export that erased its original scope/unit evidence nor an output number can restore it. Re-parse only from originals you are entitled to use.
