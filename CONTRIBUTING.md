# Contributing to bistpanel

Thanks for helping! You do not need to be a finance expert. Many tasks are about reading a Turkish financial statement and teaching the parser one more label. Turkish and English are both fine in issues and PRs.

## Setup

```bash
git clone https://github.com/<you>/bistpanel && cd bistpanel
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q
ruff check src tests
```

## Ground rules

1. **No data in the repo.** Never commit bulletins, KAP filings or vendor data. Tests use small synthetic fixtures that mimic the real formats (see `tests/conftest.py`). If you need a real example, describe it in the issue with the company code, period and KAP notification id.
2. **One change per PR, with a test.** A new label rule needs a fixture line that fails before your change and passes after it.
3. **Do not break existing outputs silently.** The parsers were validated line by line against the research code. If your change alters values for existing filings, say so in the PR and explain why the new value is right.
4. **Be polite to public servers.** Do not lower the waits in `bulletin.download`, and do not add parallel downloading.
5. **No AI-generated drive-by PRs.** AI tools are fine, but you must understand and have run what you submit.

## Where things live

| File | What to change there |
|---|---|
| `src/bistpanel/kap/items.py` | rules that map statement labels to standard items |
| `src/bistpanel/kap/legacy.py`, `html.py`, `pdf.py` | file-format parsers |
| `src/bistpanel/panel.py` | quarterly / TTM logic, publication dates |
| `src/bistpanel/actions.py` | bonus / rights issue and dividend inference |
| `src/bistpanel/bulletin.py` | bulletin download and parsing |

## Adding a label rule (the most common contribution)

1. Find a filing where an item comes out empty or wrong, and note the exact Turkish label.
2. In `tests/conftest.py`, add the line to a fixture, or create a new minimal fixture.
3. Add an assertion in `tests/test_kap.py` and check that it fails.
4. Extend the regular expression in `items.py` as narrowly as possible: anchor it with `^...$` when you can.
5. Run the whole test suite and open a PR.

## Reporting a parsing problem

Open an issue with the "Parsing problem" template. Include the company code, year and quarter, KAP notification id or file name, the item, the value you expected and the value you got.
