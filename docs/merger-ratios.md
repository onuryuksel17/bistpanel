# Merger exchange ratios

`bistpanel.mergers.load_mergers(path)` reads a local UTF-8 CSV. It returns a tuple of
`Merger` records in file order. Nothing is downloaded. Use material you have permission
to process for this purpose. The bundled `data/mergers.csv` is **a header-only
template, not a dataset**: calling the reader without a populated file raises
`NoMergerRowsError`, rather than silently treating missing coverage as “no merger”.

| Column | Meaning |
| --- | --- |
| `target` | Exchange code of the absorbed share class immediately before the exchange. |
| `acquirer` | Exchange code of the shares actually distributed at the event, **not** today's renamed code. |
| `ratio` | New acquirer shares per old target share. Positive fixed-point decimal with a dot (not a percentage or a price ratio). `Decimal` preserves the disclosed precision. |
| `effective_date` | The share distribution date (“pay dağıtım tarihi”), not the board, registration, record, payment or last trading date. ISO `YYYY-MM-DD`. |
| `source_url` | A direct HTTPS KAP disclosure link for this specific exchange. The reader checks the URL shape offline, not the truth of the filing or the rights to use it. |

For example, if a **synthetic** target share exchanges for 0.25 acquirer shares,
four target shares give one acquirer share before any fractional-lot rules.
Use a dot for the decimal even when transcribing a Turkish document. Do not premultiply by
100 or invert the ratio. Verify the share class, unit of nominal value and common share basis.

Separate target classes require separate historically correct codes. The five-column schema
cannot describe one class receiving multiple securities, elections between consideration
types, cash components, fractional cash settlement, or unresolved revisions. Do not encode
those as simple exchanges. A repeated target/date, including a conflicting or revised
record, fails the entire load. Two dates using the same code are allowed but do not imply
the same issuer. Unmatched and unverified cases must remain unpriced, not be discarded.

## Before wiring to a return engine (design only)

1. Resolve both instruments to verified, **dated** security identities; match with a class or
   ISIN if available. Do not fill in a current ticker for an unresolved past identifier.
   KAP folders and page headings can show today's code even when the share group in the
   disclosure lists the historical one.
2. Confirm distribution date, class, ratio direction and high-precision terms in the
   effective primary notice. Check for later corrections, record the publication timestamp and
   restrict it to the observation cutoff. This five-column table alone is **not** sufficient
   for an as-of return backtest.
3. Roll holdings only at the verified exchange event using the documented conversion. Handle
   trading gaps, cash/fractions and same-day distributions explicitly; never infer the
   exchange ratio from market prices or double count the delisting. Log missing joins.
4. Separately compare holdings and wealth before/after on controlled examples; release
   only after independent financial and data-rights review.

No holding, quote, return, index series or integration is produced by this change.
