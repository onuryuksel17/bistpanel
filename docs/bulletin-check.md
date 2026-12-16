# Daily equity bulletin checks

On 16 December 2026 we compared `bulletin.parse_zip` in version 0.2.0 with
the original exchange CSV files using Python's standard library CSV reader.

| Year | March sample | October sample | Equity rows |
|---|---|---|---:|
| 2023 | 14 March | 20 October | 496 + 531 |
| 2024 | 14 March | 21 October | 551 + 575 |
| 2025 | 14 March | 21 October | 590 + 592 |
| 2026 | 13 March | 21 October | 610 + 631 |

For each date, download only that day with `bulletin.download(date, date, folder)`.
Read the first CSV member in each ZIP with a semicolon delimiter. Collapse repeated
spaces in the Turkish header. Keep instrument codes ending in `.E`, check row counts
and unique codes, then compare each parsed value to the original by code.

| Source header | Output |
|---|---|
| ACILIS FIYATI | open |
| EN YUKSEK FIYAT | high |
| EN DUSUK FIYAT | low |
| KAPANIS FIYATI | close |
| A.O.F | vwap |
| TOPLAM ISLEM HACMI | value |
| TOPLAM ISLEM ADEDI | volume |

All 32,032 numeric comparisons passed at a relative tolerance of 1e-12.
The optional corporate action field was blank for most rows. These checks cover
raw fields only. Adjusted returns, corporate action interpretation and unsampled
trading days require separate checks.

To extend the sample, report the trading date, file name, number of equity rows
and any mismatched fields in [issue #7](https://github.com/onuryuksel17/bistpanel/issues/7).
Keep the original ZIP and CSV files local.
