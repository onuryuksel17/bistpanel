"""bistpanel: a toolkit for historical Borsa Istanbul equity panels from public sources.

Modules
-------
bulletin  download and parse Borsa Istanbul daily equity bulletins (raw prices for observed share records)
kap       parse KAP financial statements (legacy xls, current HTML, PDF/OCR) into standard items
panel     quarterly panel with TTM flows and point-in-time publication dates
actions   estimated total returns from prices, paid-in capital and dividends, where inputs exist
"""
__version__ = "0.5.0rc1"

from . import actions, bulletin, kap, panel  # noqa: F401

__all__ = ["actions", "bulletin", "kap", "panel", "__version__"]
