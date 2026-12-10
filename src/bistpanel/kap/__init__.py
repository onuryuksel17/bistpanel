"""KAP (Kamuyu Aydınlatma Platformu) financial statements.

legacy   ``MT_<CODE>.xls`` workbooks, about 2009Q1 – 2016Q1, with real publication timestamps
html     ``<CODES>_<id>_<YYYY>_<Q>.xls`` HTML tables, 2016Q2 onwards
pdf      PDF statements (text or scanned/OCR) for filings missing from bulk downloads
items    map parsed lines to standard items (total assets, revenue, capex, dividends paid, ...)
archive  walk folders of KAP bulk-download zips
"""
from . import archive, html, items, legacy  # noqa: F401

__all__ = ["archive", "html", "items", "legacy"]
