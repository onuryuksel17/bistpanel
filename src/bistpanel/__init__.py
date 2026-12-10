"""bistpanel: a survivorship-bias-free Borsa Istanbul firm panel from public sources.

Modules
-------
bulletin  download and parse Borsa Istanbul daily equity bulletins (raw prices, all listed shares)
kap       parse KAP financial statements (legacy xls, current HTML, PDF/OCR) into standard items
panel     quarterly panel with TTM flows and point-in-time publication dates
actions   total-return series from raw prices + paid-in capital + dividends (works for delisted firms)
"""
__version__ = "0.1.0"

from . import actions, bulletin, kap, panel  # noqa: F401

__all__ = ["actions", "bulletin", "kap", "panel", "__version__"]
