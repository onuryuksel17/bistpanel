# Starter issues

Each block below is ready to be opened as a GitHub issue. Labels: `good first issue` for small, self-contained tasks and `help wanted` for larger ones.

---

## 1. Add `ytd_cogs` (Satışların Maliyeti) to the standard items
**Labels:** good first issue, kap

The income statement has a cost-of-sales line (`Satışların Maliyeti (-)`), but it is not extracted yet.

- In `src/bistpanel/kap/items.py`, add `ytd_cogs` to `ITEMS` and `_SHORT`, plus a rule in `_extract_short`.
- Add the line to both fixtures in `tests/conftest.py` (legacy and HTML) and assert the value in `tests/test_kap.py`.

**Done when:** both templates return the value with the sign as reported, and all tests pass.

---

## 2. Add `ytd_operating_profit` (Esas Faaliyet Karı/Zararı)
**Labels:** good first issue, kap

Same pattern as #1, for `ESAS FAALİYET KARI (ZARARI)` and the older `FAALİYET KARI/ZARARI`.

**Done when:** the item is extracted in both templates and covered by tests.

---

## 3. Add working-capital detail items: inventories, trade receivables, trade payables
**Labels:** good first issue, kap

Add `inventories` (`Stoklar`), `trade_receivables` (`Ticari Alacaklar`, current block only) and `trade_payables` (`Ticari Borçlar`, current block only).

Take care that the long-term block repeats these labels. Use the row positions of the current-assets and current-liabilities totals, as `st_debt` does.

**Done when:** the long-term lines are not picked up; tests cover both templates.

---

## 4. Add `ytd_cfo` (İşletme Faaliyetlerinden Nakit Akışları)
**Labels:** good first issue, kap

Extract total cash flow from operations. Watch for the many spellings: `İşletme Faaliyetlerinden Kaynaklanan Net Nakit`, `İŞLETME FAALİYETLERİNDEN NAKİT AKIŞLARI`, and others.

**Done when:** a test checks at least two spellings.

---

## 5. Balance-sheet consistency check
**Labels:** good first issue, quality

Add `items.check_balance(df, tol=0.01)`. It returns the rows where `total_assets` differs from total liabilities plus `total_equity` by more than `tol`. Total liabilities would need to be extracted first; alternatively, compare `current_assets` with `total_assets` as a simpler sanity check.

**Done when:** the function is documented, has tests, and is mentioned in the README "How reliable is it?" section.

---

## 6. Split multi-class KAP codes into a list
**Labels:** good first issue, kap

For companies with several share classes, current-template files are named like `KRDMA_KRDMB_KRDMD_<id>_<YYYY>_<Q>.xls`. `items.from_html` stores the whole string in `code`.

Add a `codes` list column and a `primary_code` column, chosen by a simple, documented rule, so users can join with bulletin prices.

**Done when:** tests cover single-class and multi-class names.

---

## 7. Test the bulletin parser on 2023–2026 bulletins
**Labels:** good first issue, bulletin

The parser was validated on 2008–2022 bulletins. Download a few recent days with `bistpanel bulletin-download` and check that all columns are filled. If the format changed, fix the column mapping.

Do not commit the files. Describe what you checked in the PR.

**Done when:** a short note is added to the README, plus a parser fix if one was needed.

---

## 8. `bistpanel actions` CLI command
**Labels:** good first issue, cli

Add a sub-command that takes a prices file (output of `bulletin-parse`) and an items file. It writes monthly total returns for all companies using `actions.adjust_firm` and `actions.monthly`, plus the event log as a CSV.

**Done when:** the command has a test using the synthetic fixtures in `tests/test_panel_actions.py`.

---

## 9. Turkish README
**Labels:** good first issue, docs

Add `README.tr.md` with the Turkish version of the README, and link it from the top of `README.md`.

**Done when:** the Turkish README covers the same sections as the English one and is linked from it.

---

## 10. KAP label glossary (Turkish–English)
**Labels:** good first issue, docs

Add `docs/glossary.md`: a table with each Turkish statement label used by the rules in `items.py`, its English meaning and the standard item it maps to.

**Done when:** every rule in `items.py` has an entry in the glossary.

---

## 11. Optional parallel parsing for bulletins
**Labels:** good first issue, performance

`bulletin.parse_dir` is single-process. Add a `workers` argument as in `kap.archive.parse_folder`, keeping the output order deterministic.

**Done when:** a test checks that `workers=1` and `workers=2` give identical output.

---

## 12. Example notebook: how big is survivorship bias on BIST?
**Labels:** good first issue, docs

Using parsed bulletins, count the shares that appear and disappear each year. Compare an equal-weighted index of all shares with one restricted to today's survivors.

Commit only the notebook with outputs cleared, plus a short summary in `docs/`.

**Done when:** the notebook and the summary are in the repository and the notebook runs on freshly parsed bulletins.

---

## 13. Distinguish rights issues from bonus issues using KAP announcements
**Labels:** help wanted, actions

`actions.adjust_firm` infers the type of a capital increase from prices. Small rights issues on high-priced stocks are misread as bonus issues: see the `xfail` test `test_small_rights_issue_is_not_mistaken_for_bonus`.

Add an optional `events` argument with known event dates and types, for example from KAP "sermaye artırımı" announcements, and use it when available.

**Done when:** the `xfail` test passes when events are supplied.

---

## 14. Statement templates for banks and insurers
**Labels:** help wanted, kap

Banks (BDDK format) and insurers use different statement layouts; most items stay empty for them. Start with banks: total assets, loans, deposits, equity and net income.

**Done when:** bank statements return these items and tests cover them.

---

## 15. Ticker-change chains
**Labels:** help wanted, bulletin

Companies change ticker codes over time. Borsa Istanbul publishes a list of code changes. Add `bulletin.apply_code_changes(prices, changes)`, which maps old codes to the current one so that price histories join up. Users supply the list file.

**Done when:** the function is covered by synthetic tests.
