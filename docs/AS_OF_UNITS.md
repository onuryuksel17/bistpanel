# Quarterly panel at one verified cutoff

Use `bistpanel.panel.quarterly_panel_as_of` to build quarterly and trailing-twelve-month figures without letting later filings or a cross-history unit median change the unit treatment. The existing `quarterly_panel` still has its original defaults. This is an opt-in snapshot for one cutoff, not a panel precomputed for every historical information date.

```python
from bistpanel import panel

# These are synthetic standard-item rows. unit_to_tl means multiplier to TL.
# Most KAP parsers have already converted their outputs: after checking that
# the input values are in TL, set unit_to_tl=1. Do not convert them twice.
filings = standard_items.copy()
filings["unit_to_tl"] = 1.0
snapshot = panel.quarterly_panel_as_of(
    filings, verified_publication_times, "2026-06-12T18:42:36+03:00"
)
```

## Selection first, scaling second

1. Provide complete original and amended standard item rows with `code`, `year`, `quarter`, `statement_type` and `notification_id`. Provide the actual publication timestamp for **every** supplied notification. Explicit UTC offsets work; naive timestamps mean Istanbul local time, and the cutoff is inclusive. A missing time cannot establish whether a row was visible; it raises an error rather than using a period end, a statutory lag or an estimated date.
2. The latest whole filing available at that instant wins, per company, period and statement scope. Ties at the winning publication timestamp are errors. The caller verifies what each statement label denotes; this helper does not authenticate the label's scope. Use one consistently labeled, verified statement scope **per company across the selected periods** (e.g. the same consolidated scope, or the same standalone scope). If both are present, select the intended scope explicitly before calling. This path does not blend distinct filing rows, use an older field to fill a revision's gap, or align cohorts across a change in scope.
3. Each **selected** row needs an explicit positive finite `unit_to_tl`. Use 1 for already-normalized TL or 1,000 for correctly verified raw thousand-TL values. A missing or invalid multiplier raises an error that identifies the selected filing(s); a later or superseded filing's unit evidence does not enter this snapshot. The caller must keep each original row immutable and supply only unit evidence known by the cutoff; adding independent knowledge to an old row would give the helper a different historical input. The multiplier is only applied to standard monetary item columns. It is not currency conversion, and assumes one verified unit for the selected row's amounts. A real increase in nominal capital is not evidence of a scaling error.
4. Quarterly and TTM computations use the ordinary panel formulas without the history-based unit heuristic. Missing items are still subject to the existing missing-data/formula conventions. The result retains the standard quarterly panel shape and actual publication date (the usual date-only output). Only quarters with a reported balance sheet are included. For exact notification and timestamp provenance, keep the original inputs or inspect `filings_as_of` separately.

The helper cannot verify supplied release times or units for you, reconstruct unavailable originals, or make a missing statement scope knowable. If economics depend on currency restatements or mixed sourcing, obtain independent evidence. It does not change the behaviour of legacy callers or prove that a historical investment backtest is valid.
