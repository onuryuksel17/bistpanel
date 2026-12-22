"""KAP legacy financial-statement template (``MT_<CODE>.xls``, roughly 2009Q1 – 2016Q1).

Each workbook starts with a header line such as::

    ŞİRKET ÜNVANI / KOD , 2012/9 Aylık [...] 08.11.2012 17:45:12

which carries the period and the real publication timestamp. Sections (balance sheet, income
statement, cash flow, ...) follow, each with "Cari Dönem" (current) and "Önceki Dönem" (previous)
columns and a "Raporlama Birimi" (reporting unit) row. Values are scaled to TL only for explicitly recognized TL declarations;
foreign, missing or unclear units stay missing. Current and previous columns
use their own reporting-unit cell, not each other's currency or scale.
"""
from __future__ import annotations

import io
import os
import re
import unicodedata
import warnings
from calendar import monthrange
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .._text import statement_scope, tr_number
from .items import _EVIDENCE, _FLOW_MONTH_NAME, _FLOW_MONTHS, _NET_TOTAL, _PARENT_MEMBER, _allocation_key, _flow_window, _header_key, _tl_observation

SECTIONS = [
    ("balance", re.compile(r"^(Bilanço|Finansal Durum Tablosu)", re.I)),
    ("income", re.compile(r"^(Gelir Tablosu|K[aâ]r veya Zarar Tablosu|K[aâ]r veya Zarar ve Diğer)", re.I)),
    ("comprehensive", re.compile(r"^(Kapsamlı Gelir Tablosu|Diğer Kapsamlı Gelir Tablosu)", re.I)),
    ("cashflow", re.compile(r"^Nakit Ak", re.I)),
    ("equity_changes", re.compile(r"^(Özsermaye|Özkaynak) Değişim", re.I)),
    ("notes", re.compile(r"^Finansal Tablo Dipnot", re.I)),
]
_SKIP = {None, "equity_changes", "notes"}
HEADER = re.compile(
    r"^(.*?)/\s*([A-Z0-9\-]+)\s*,\s*(\d{4})/(\d+ Aylık|Yıllık)\s*"
    r"\[(?P<scope>[^\]]*)\]\s*(?P<date>[\d.]+)?\s*(?P<time>[\d:]+)?"
)
# The issuer field may contain punctuation and slashes. Only inspect a code list
# immediately before a filing period, never the filename or free-form scope.
_TITLE_BEFORE_PERIOD = re.compile(r"^(.*),\s*\d{4}\s*/\s*(?:\d+\s+AYLIK|YILLIK)\s*\[", re.I)
_TITLE_LIKE = re.compile(r"\d{4}\s*/\s*(?:\d+\s*AYLIK|YILLIK)", re.I)
_CODE = r"[A-Z0-9]+(?:-[A-Z0-9]+)*"
_CODE_SEP = r"(?:\s*[,;/+|&_]\s*|\s+-\s+|\s+)"
_MULTI_CODE_TAIL = re.compile(rf"/\s*{_CODE}(?:{_CODE_SEP}{_CODE})+\s*$")


def _check_codes(label):
    # The reporting-period words are case-insensitive, but ticker tokens are
    # native ASCII capitals. Folding an issuer such as “Taahhüt” creates a fake ticker.
    raw_title = " ".join(unicodedata.normalize("NFC", label).split())
    if (title := _TITLE_BEFORE_PERIOD.match(raw_title)) and _MULTI_CODE_TAIL.search(title[1]):
        raise ValueError("multiple_codes: legacy statements with more than one share code are not supported")


_SCOPE_HEADERS = {"FINANSAL TABLO TURU", "FINANSAL TABLO TURU:", "FINANSAL TABLO TURU :"}
_PERIOD_HEADER = re.compile(r"(CARI|ONCEKI) DONEM(?: (3 AYLIK|TOPLAM|TP|YP))?")
PERIOD_TO_QUARTER = {"3 Aylık": 1, "6 Aylık": 2, "9 Aylık": 3, "Yıllık": 4}


def _period_layout(role):
    """Return primary YTD columns and every physical column bound to each period."""
    declarations = []
    for col, text in enumerate(role):
        match = _PERIOD_HEADER.fullmatch(text)
        if match:
            declarations.append((col, match[1], match[2] or ""))
    if not declarations:
        return None
    primary = {}
    columns = {"CARI": set(), "ONCEKI": set()}
    styles = {}
    for period in ("CARI", "ONCEKI"):
        own = [record for record in declarations if record[1] == period]
        columns[period] = {record[0] for record in own}
        totals = [record for record in own if record[2] in {"", "TOPLAM"}]
        if len(totals) > 1 or (own and not totals):
            raise ValueError("ambiguous legacy period header: repeated or auxiliary-only current/previous period columns")
        if not totals:
            continue
        col, _, style = totals[0]
        primary[period] = col
        styles[period] = style
        allowed = {"", "3 AYLIK"} if not style else {"TOPLAM", "TP", "YP"}
        if any(record[2] not in allowed for record in own):
            raise ValueError("ambiguous legacy period header: incompatible period/currency columns")
    if "ONCEKI" in primary and "CARI" not in primary:
        # Some vertical templates use a standalone label in column zero; it is not a value-column declaration.
        if all(record[0] == 0 for record in declarations):
            return None
        raise ValueError("unsupported legacy period header without current column")
    if len(set(styles.values())) > 1:
        raise ValueError("ambiguous legacy period header: mixed current and previous layouts")
    return primary.get("CARI"), primary.get("ONCEKI"), columns


def _title_completed_period(value, year, quarter):
    """Complete only explicitly incomplete legacy cells from a matching title period."""
    text = _header_key(value)
    if not year or not quarter or not 1 <= quarter <= 4:
        return text
    end = f"{monthrange(year, 3 * quarter)[1]:02d}.{3 * quarter:02d}.{year:04d}"
    if text in {"GG.AA.YYYY", "GG/AA/YYYY", "GG-AA-YYYY"} or text == f"{year:04d}":
        return end
    match = re.fullmatch(r"(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{2})", text)
    if match and int(match[3]) == year % 100:
        candidate = f"{int(match[1]):02d}.{int(match[2]):02d}.{year:04d}"
        if candidate == end:
            return end
    return text


_CLAIM_DATE = (
    rf"(?:(?<!\d)(?P<{{0}}d>\d{{{{1,2}}}})(?: *[./] *(?P<{{0}}m>\d{{{{1,2}}}})(?!\d)| *(?P<{{0}}n>{_FLOW_MONTH_NAME}))"
    r"(?: *[./]? *(?P<{0}y>\d{{4}}|\d{{2}})(?!\d))?|(?<!\d)(?P<{0}c>\d{{8}})(?!\d))"
)
_CLAIM_RANGE = re.compile(_CLAIM_DATE.format("a") + r" *[./]? *[-–—] *[./]? *" + _CLAIM_DATE.format("b"))
_CLAIM_POINT = re.compile(_CLAIM_DATE.format("a"))
_CLAIM_SPAN = re.compile(r"(?<!\d)(\d{1,2}|UC|ALTI|DOKUZ|ON ?IKI)[ -]*AY(?:LIK)?\b")
_PERIOD_HINT = re.compile(
    rf"\bAY(?:LIK|DA)?\b|YARI ?YIL(?:LIK)?|CEYREK|{_FLOW_MONTH_NAME}|\bARA DONEM|\b(?:I{{1,3}}|IV)\b\.? ?DONEM|(?<=\d)[-/ ]+(?:I{{1,3}}|IV)\b"
)
_PERIOD_WORDS = re.compile(
    r"(?:CARI |ONCEKI |HESAP |ARA )*DONEM(?:I|INE|LIK)?|TARIH(?:I|LI|INDE)?|ITIBARIYL[AE]|SONA EREN|ARASI|\b(?:ILE|AIT|VE|YILI?|YILLIK|SON)\b"
    r"|[\s:;,.()'\"/-]+"
)
_NUMBER_WORDS = re.compile(r"\b(?:IKI|IKINCI|UC|UCUNCU|DORDUNCU|ALTI|DOKUZ|ILK|BIRINCI|\d{1,2})\b")
# Reporting units and the communiqué number are no periods.
_NOT_A_PERIOD = re.compile(r"\b1(?:[. ]?000){0,2} ?(?=(?:TL|TRY|TURK)\b)|\bSERI ?:? ?[IVX]+ ?,? ?NO ?:? ?\d+")


def _claim_date(match, side, default_year=None):
    if compact := match[side + "c"]:
        day, month, year = int(compact[:2]), int(compact[2:4]), int(compact[4:])
    else:
        year = match[side + "y"]
        if year is None and default_year is None:
            return None
        year = default_year if year is None else int(year) + (2000 if len(year) == 2 else 0)
        day, month = int(match[side + "d"]), int(match[side + "m"] or _FLOW_MONTHS[match[side + "n"]])
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _plain_dates(text):
    """Write ISO and dashed dates, also native Excel ones, the way the rest of the code reads them."""
    text = re.sub(r"(\d{4})-(\d{2})-(\d{2})(?:[ T]00:00(?::00)?)?(?!\d)", r"\3.\2.\1", _header_key(text))
    return re.sub(r"(?<!\d)(\d{2})-(\d{2})-(\d{4})(?!\d)", r"\1.\2.\3", text)


def _span_months(said):
    return {"UC": 3, "ALTI": 6, "DOKUZ": 9}.get(said) or (int(said) if said.isdigit() else 12)


def _claims(text, year, quarter, *, points=True):
    """All statements about a reporting period inside one text, relative to the filing's own.

    "dated": ends with (or spans) the filing period; "conflict": another span or end of this
    year; "earlier": the comparative period. Reads more spellings than the parser accepts
    for amounts, because evidence against a period must not depend on its spelling.
    """
    text = _plain_dates(text)
    if not year or not quarter:
        return set()
    end = date(year, 3 * quarter, monthrange(year, 3 * quarter)[1])
    # Balance sheets compare with the last year end, flows with the same span a year before.
    past = {date(year - 1, 12, 31), end.replace(year=year - 1, day=monthrange(year - 1, end.month)[1])}
    found = set()

    def note(start, stop):
        if stop == end and (start is None or start == date(year, 1, 1)):
            found.add("dated")
        elif stop in past and (start is None or start == date(year - 1, 1, 1)):
            found.add("earlier")
        else:
            found.add("conflict")

    rest = text
    for match in _CLAIM_RANGE.finditer(text):
        if (stop := _claim_date(match, "b")) and (start := _claim_date(match, "a", stop.year)):
            note(start, stop)
            rest = rest.replace(match[0], " ")
    for match in _CLAIM_POINT.finditer(rest):
        if stop := _claim_date(match, "a"):
            rest = rest.replace(match[0], " ")
            if points and (stop.month, stop.day) != (1, 1):  # else the start of a span
                note(None, stop)
    for match in _CLAIM_SPAN.finditer(rest):
        found.add("span" if _span_months(match[1]) == 3 * quarter else "conflict")
        rest = rest.replace(match[0], " ")
    if re.search(r"(?<=\d)[-/ ]+(?:I{1,3}|IV)\b", rest):
        found.add("conflict")
    # Whatever is left and still speaks of time was not understood. It outranks a date beside it.
    rest = re.sub(rf"(?<![\d./]){year}(?![\d./])|(?<![\d./]){year - 1}(?![\d./])", " ", _NOT_A_PERIOD.sub(" ", rest))
    if re.search(r"\d", rest) or _PERIOD_HINT.search(rest):
        found.add("conflict")
    return found


def _period_claim(text, year, quarter):
    """Evidence of a period cell or a statement heading: "dated", "conflict" or None.

    A blank GG.AA.YYYY template or a bare year neither proves nor contradicts the title.
    """
    found = _claims(text, year, quarter)
    if "conflict" in found:
        return "conflict"
    return "dated" if "dated" in found else "conflict" if "earlier" in found else None


def _row_claim(cells, year, quarter, *, points):
    """Evidence of a row whose cells are not (yet) tied to a period column.

    The current period is printed first. Columns to its right legitimately show the
    comparative period or the last three months.
    """
    for cell in cells:
        found = _claims(cell, year, quarter, points=points) if isinstance(cell, str) and cell else set()
        if "conflict" in found:
            return "conflict"
        if "dated" in found:
            return "dated"
        if "earlier" in found:
            break
    return None


def _says_period_only(text):
    """Nothing but dates, spans and words about periods: not an item that merely mentions one."""
    text = _CLAIM_SPAN.sub(" ", _CLAIM_POINT.sub(" ", _CLAIM_RANGE.sub(" ", _plain_dates(text))))
    text = _NUMBER_WORDS.sub(" ", _PERIOD_HINT.sub(" ", re.sub(r"\b\d{4}\b", " ", text)))
    return not _PERIOD_WORDS.sub("", text)


_MONTH_RANGE = re.compile(rf"\b({_FLOW_MONTH_NAME})(?: (\d{{4}}))? *[-–—/] *({_FLOW_MONTH_NAME})\b(?: (\d{{4}}))?")
# Wider than the interval accepted above a column: contradicting evidence counts in any spelling.
_ANY_RANGE = re.compile(_CLAIM_DATE.format("a") + r" *[./]? *(?:[-–—/_~]|\bIL[EA]\b) *[-./]? *" + _CLAIM_DATE.format("b"))
_BALANCE_HEADING = re.compile(r"TABLO|DONEM|BILANCO")
_FLOW_HEADING = re.compile(r"TABLO|DONEM|DENETIM|KONSOLIDE|\bSOLO\b|^\(?\d{1,2}[./ ]")
# Dates of the approval, audit or publication are none of the balance sheet.
_OTHER_DATES = re.compile(r"\b(?:ONAY|YAYIN|YAYIM|ILAN|IMZA|KURUL|DENET|RAPOR(?!LAMA))")
_COMPARATIVE_PART = re.compile(r"(?:ONCEKI|GECMIS|KARSILASTIRMALI) DONEM.*?(?=CARI DONEM|$)")
_COUNT = r"(?:\d{1,2}|UC|ALTI|DOKUZ|ON ?IKI)"
_COUNT_TWICE = re.compile(rf"\b({_COUNT}) *\( *{_COUNT} *\)")  # "3 (Üç) Aylık"
_COUNT_IN_BRACKETS = re.compile(rf"\( *({_COUNT}) *\) *(?=AY)")


def _month_or_quarter(year, number):
    """Months a "2012/3" may mean: March or, written with one digit, the third quarter."""
    return {(int(year), int(number)), *([(int(year), 3 * int(number))] if len(number) == 1 and int(number) <= 4 else [])}


_SPELLED_MONTH = (
    (re.compile(rf"\b({_FLOW_MONTH_NAME})[ ./-]*(\d{{4}})(?!\d)"), lambda m: {(int(m[2]), _FLOW_MONTHS[m[1]])}),
    (re.compile(rf"(?<!\d)(\d{{4}})[ ./-]*({_FLOW_MONTH_NAME})\b"), lambda m: {(int(m[1]), _FLOW_MONTHS[m[2]])}),
    (re.compile(r"(?<![\d.])\d{1,2}[-. ]+(\d{1,2})[-. ]+(\d{4})(?!\d)"), lambda m: {(int(m[2]), int(m[1]))}),
    (re.compile(r"(?<![\d.])(\d{4}) */ *(\d{1,2})(?!\d)"), lambda m: _month_or_quarter(m[1], m[2])),
    (re.compile(r"(?<![\d./-])(\d{1,2}) *[./-] *(\d{4})(?!\d)"), lambda m: _month_or_quarter(m[2], m[1])),
)


def _stated_dates(text):
    """Intervals, single dates and the rest of a text. "30.09.2012 - 31.12.2011" are two dates, no interval."""
    text = _plain_dates(text)
    spans, points = [], []
    for match in list(_ANY_RANGE.finditer(text)):
        if not (stop := _claim_date(match, "b")):
            continue
        start = _claim_date(match, "a", stop.year)
        two_ends = start and (start + timedelta(days=1)).day == 1 and start.year != stop.year
        if start and start < stop and not two_ends:
            spans.append((start, stop))
        else:
            points += [day for day in (start, stop) if day]
        text = text.replace(match[0], " ")
    for match in list(_CLAIM_POINT.finditer(text)):
        if day := _claim_date(match, "a"):
            points.append(day)
            text = text.replace(match[0], " ")
    return spans, points, text


def _names_own_span(texts, year, quarter):
    """Whether a flow statement's heading names the filing's year to date; None if it names no span.

    Compared by month, so that a day slip is not another span.
    """
    if not year or not quarter:
        return None
    own = (year, 1), (year, 3 * quarter)
    named = []
    for text in texts:
        spans, _, rest = _stated_dates(text)
        named += [((start.year, start.month), (stop.year, stop.month)) == own for start, stop in spans]
        for first, first_year, last, last_year in _MONTH_RANGE.findall(rest):
            first, last, last_year = _FLOW_MONTHS[first], _FLOW_MONTHS[last], last_year or first_year or str(year)
            if first < last and first_year in ("", last_year):
                named.append((first, last, last_year) == (1, 3 * quarter, str(year)))
        rest = _COUNT_IN_BRACKETS.sub(r"\1 ", _COUNT_TWICE.sub(r"\1", rest))
        named += [_span_months(match[1]) == 3 * quarter for match in _CLAIM_SPAN.finditer(rest)]
        if re.search(r"YARI ?YIL", rest):
            named.append(quarter == 2)
    return any(named) if named else None


def _other_end(text, year, quarter, *, column=False):
    """The period end a text states, False if it is the filing's own month, None if there is none.

    Day slips such as 30.03. for 31.03. are not another date; another month or year is. Spellings
    the parser does not accept as dates still count here, in a period cell even a lone month or year.
    """
    if not year or not quarter:
        return None
    spans, points, rest = _stated_dates(text)
    found = [{(day.year, day.month)} for day in [*(stop for _, stop in spans), *points]]
    for pattern, read in _SPELLED_MONTH:
        if not found:
            found = [ends for ends in map(read, pattern.finditer(rest)) if all(1 <= m <= 12 for _, m in ends)]
    if not found and column:
        years = {int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", rest)}
        months = {_FLOW_MONTHS[name] for name in re.findall(rf"\b({_FLOW_MONTH_NAME})\b", rest)}
        if years and year not in years or months and 3 * quarter not in months:
            return " ".join(rest.split())
    if not found:
        return None
    return False if any((year, 3 * quarter) in ends for ends in found) else "{}-{:02d}".format(*min(found[0]))


#: Output columns of :func:`parse_bytes`.
COLUMNS = ["section", "row", "label", "current", "previous", "name", "code", "year", "period", "quarter",
           "published", "statement_type", "source_file", *_EVIDENCE, "current_flow_interval", "previous_flow_interval",
           "filing_period_evidence"]


_THOUSAND_TL_SPELLINGS = frozenset({"Bin TL", "BinTL", "BİN TL", "Bin T.L.", "TL (Bin)", "1.000 TL"})
_TL_UNIT = re.compile(r"(?:(BIN|MILYON|1\.000\.000|1\.000|1000000|1000|1) )?(?:TL|TRY|TURK LIRASI)")


def _unit_multiplier(u: str) -> float:
    """Scale only a complete, unambiguous TL declaration; never convert FX."""
    # New compact/punctuated spellings are literal: no fuzzy punctuation, case or currency expansion.
    if isinstance(u, str) and u.strip() in _THOUSAND_TL_SPELLINGS:
        return 1_000.0
    unit = _header_key(u)
    if unit.startswith("(") and unit.endswith(")"):
        unit = unit[1:-1].strip()
    match = _TL_UNIT.fullmatch(unit)
    if not match:
        return np.nan
    scale = match[1]
    if scale in {"MILYON", "1.000.000", "1000000"}:
        return 1e6
    if scale in {"BIN", "1.000", "1000"}:
        return 1e3
    return 1.0


def _repeated_statements(frame, observations):
    """Do not splice conflicting revisions of a statement; unrelated statements survive."""
    # A print template can also contain wholly empty repeated sections. Blank
    # groups or disjoint rows without unit proof cannot supply an alternative value.
    versions = frame[["section", "_table"]].drop_duplicates()
    repeated = versions.loc[versions.section.duplicated(), "section"].unique()
    for section in repeated:
        selected = frame.section.eq(section)
        copies = []
        for table, block in frame.loc[selected].groupby("_table", sort=False):
            # Same label in, e.g., a P&L and an OCI distribution belongs to
            # different blocks. Compare semantic rows, not just a bag of numbers.
            occurrences = {}
            keys = set()
            category = ""
            has_amount = False
            zero_without_unit, locations = set(), {}
            for index, row in block.iterrows():
                label = _header_key(row.label)
                sides, uncertain_zero = [], []
                for n, side in enumerate(("current", "previous")):
                    token = observations[index][n][4]
                    value, status = row[side], row[f"{side}_tl_status"]
                    span = row[f"{side}_flow_interval"]
                    span = None if pd.isna(span) else span
                    if pd.notna(value):
                        sides.append((value, status, span))
                        has_amount = True
                    elif status == "unverified_unit" and observations[index][n][0] == 0:
                        # A currency cannot prove a different magnitude for raw zero. It still
                        # cannot authorize a reported TL zero: veto this cell in every copy.
                        sides.append((0.0, "ok", span))
                        uncertain_zero.append(side)
                    elif token is None or pd.isna(token) or _header_key(token) in {"", "-"}:
                        sides.append(None)
                    else:
                        # An unverifiable cell is not an alternative zero, blank,
                        # or source of corroboration for its verified counterpart.
                        sides.append((_header_key(token), status, span))
                if sides == [None, None]:
                    category = label
                else:
                    keys.add(label)
                    identity = (category, label)
                    previous = occurrences.setdefault(identity, [])
                    location = (identity, len(previous))
                    locations[location] = index
                    zero_without_unit.update((location, side) for side in uncertain_zero)
                    previous.append(tuple(sides))
            if keys:
                copies.append((table, occurrences, keys, has_amount, zero_without_unit, locations))
        if len(copies) < 2:
            continue
        proven = set().union(*(keys for _, _, keys, ready, _, _ in copies if ready))
        candidates = [(table, signature, zeros, row_ids) for table, signature, keys, ready, zeros, row_ids in copies if ready or keys & proven]
        if len(candidates) < 2:
            continue
        if all(version[1] == candidates[0][1] for version in candidates[1:]):
            unresolved = set().union(*(version[2] for version in candidates))
            if unresolved:
                warnings.warn(f"unverified unit for zero in repeated legacy {section} table sets; affected cells left missing",
                              UserWarning, stacklevel=3)
                for location, side in unresolved:
                    index = candidates[0][3][location]
                    frame.loc[index, [side, f"verified_{side}_tl"]] = np.nan
                    frame.at[index, f"{side}_tl_status"] = "unverified_unit"
            # Identical even if unique item lines changed order. Keep one complete
            # instance, rather than arbitrarily choosing a value per line.
            frame = frame.loc[~frame["_table"].isin([table for table, *_ in candidates[1:]])].copy()
            continue
        warnings.warn(f"conflicting legacy {section} table sets; all amounts in this statement left missing",
                      UserWarning, stacklevel=3)
        for side in ("current", "previous"):
            frame.loc[selected, [side, f"verified_{side}_tl"]] = np.nan
            frame.loc[selected, f"{side}_tl_status"] = "conflicting_table_sets"
            frame.loc[selected, f"{side}_flow_interval"] = None
    return frame


def _drop_other_periods(rows, observations, other_period, own_date, conflicts, explicit_windows, invalid_periods):
    """Withhold statements that state another period than the filing, adding to ``invalid_periods``.

    A column with its own explicit year-to-date interval outranks the heading above it. A
    balance sheet dated otherwise stays only if the income statement, dated explicitly for the
    filing period, reports the same net profit: the date is then a typing error.
    """
    profits, dated_profits = {}, set()
    for (section, table, _, _, label, amount, _), ((_, _, _, scope, _), _) in zip(rows, observations):
        if not np.isfinite(amount) or amount == 0 or scope in conflicts:
            continue
        key = _allocation_key(label)
        if section == "balance" and re.match(r"NET DONEM KARI?\b", key):
            profits.setdefault(table, set()).add(amount)
        elif (section in {"income", "comprehensive"} and scope in explicit_windows and scope not in invalid_periods
              and (key == _PARENT_MEMBER or _NET_TOTAL.fullmatch(key))):
            dated_profits.add(amount)
    dropped = {}
    for (section, table, *_), sides in zip(rows, observations):
        if table not in other_period:
            continue
        if section == "balance":
            if table in own_date or profits.get(table, set()) & dated_profits:
                continue
            scopes = [side[3] for side in sides]
        else:
            scopes = [side[3] for side in sides if side[3] not in explicit_windows]
        invalid_periods.update(scopes)
        if any(not np.isnan(side[0]) and side[3] in scopes for side in sides):
            dropped[table] = section, other_period[table]
    for section, stated in dropped.values():
        warnings.warn(f"legacy {section} statement states another period than its filing ({stated}); its amounts left missing",
                      UserWarning, stacklevel=3)


def parse_bytes(b: bytes, file_name: str = "") -> pd.DataFrame:
    """Parse one legacy ``MT_*.xls`` workbook into a long table (one row per statement line)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        v = pd.read_excel(io.BytesIO(b), header=None, dtype=object, keep_default_na=False)
    lab = v[0].map(lambda x: str(x).strip() if pd.notna(x) else "")
    # Some exports list the annexes of the disclosure first. The identity row then follows
    # further down; it is used only if the whole sheet holds a single one.
    top = 0
    if len(lab) and not HEADER.match(lab.iloc[0]):
        titles = [i for i, text in enumerate(lab) if _TITLE_LIKE.search(text)]
        named = re.fullmatch(r"MT_(.+)\.xlsx?", os.path.basename(file_name.split("::")[-1]), re.I)
        if titles and len({lab.iloc[i] for i in titles}) == 1 and (own := HEADER.match(lab.iloc[titles[0]])):
            # An annex may cite another filing. The file name has to name the same share.
            if named and named[1].upper() == own[2]:
                top = titles[0]
    h = HEADER.match(lab.iloc[top]) if len(lab) else None
    # Check displaced or repeated filing titles, not just a previously valid first
    # one. An explicit code list must never become the filename or first issuer.
    for possible_title in lab[lab.str.contains("/", regex=False) & lab.str.contains("[", regex=False)]:
        _check_codes(possible_title)
    base = os.path.basename(file_name.split("::")[-1])
    meta = dict(
        name=h.group(1).strip() if h else "",
        code=h.group(2) if h else base[3:-4],
        year=int(h.group(3)) if h else None,
        period=h.group(4) if h else None,
        published=((h["date"] or "") + " " + (h["time"] or "")).strip() if h else "",
    )
    allocation = 0
    rows = []
    sec = table = None
    ccur = cprev = None
    scope_columns = {"CARI": set(), "ONCEKI": set()}
    current_scopes: set[str] = set()
    previous_scopes: set[str] = set()
    if h and (key := statement_scope(h["scope"])):
        current_scopes.add(key)

    def apply_scope(scope_cells):
        # A spacer may hold the row label, but declarations must stay in the named period cells.
        tokens = [_header_key(x) for x in scope_cells]
        tags = [col for col, text in enumerate(tokens) if text in _SCOPE_HEADERS]
        period_cols = scope_columns["CARI"] | scope_columns["ONCEKI"]
        if (len(tags) != 1 or tags[0] >= min(period_cols)
                or any(text for col, text in enumerate(tokens) if col not in period_cols and col != tags[0])):
            raise ValueError("ambiguous legacy statement scope layout; unbound declaration or label")
        for period, evidence in (("CARI", current_scopes), ("ONCEKI", previous_scopes)):
            for col in scope_columns[period]:
                if declared := tokens[col]:
                    evidence.add(statement_scope(declared) or declared)
        if len(current_scopes) > 1:
            raise ValueError("conflicting legacy statement scopes in the current period; one extract cannot represent multiple scopes")

    # Track only contradictions in the *same physical period column*. Scales and
    # conversion still come exclusively from A0's mult/prev_mult, never a second parser.
    declarations = {}
    conflicts = set()
    observations = []
    # A repeated period header opens a new block with its own unit. Two different units inside
    # one block leave no way to tell which of them its amounts are in.
    unit_blocks, contradictory = [], set()
    block, declared, header_since = [None, None], [None, None], True
    cur_scope = prev_scope = None
    pending = pending_scope = None
    preheader_clear = True
    invalid_periods = set()
    # Never infer a duration from the document title or another statement/physical column.
    explicit_windows = {}
    other_period = {}  # table -> what its own heading or balance-sheet date says instead of the filing period
    own_date, other_date = set(), set()  # balance sheets by what their "Dönem" cell states
    flow_ends = []  # the same for the current columns and headings of the flow statements
    headings = {}
    with_amounts = set()
    claims = set()  # what the whole workbook states about its current period; an amount-free table counts too
    filed_year = meta["year"]
    filed_quarter = PERIOD_TO_QUARTER.get(meta["period"])
    mult = prev_mult = np.nan
    for i in range(top + 1, len(v)):
        previous_unit, pending = pending, None  # exactly adjacent rows, never across a blank or a section
        before_scope, pending_scope = pending_scope, None
        label = lab.iloc[i]
        section_label = unicodedata.normalize("NFC", label)
        for nm, rx in SECTIONS:
            if rx.match(section_label) and all(pd.isna(x) or str(x).strip() == "" for x in v.iloc[i, 1:4]):
                sec, table = nm, i
                allocation = 0
                ccur = cprev = None
                scope_columns = {"CARI": set(), "ONCEKI": set()}
                cur_scope = prev_scope = None
                previous_unit = before_scope = None
                preheader_clear = True
                mult = prev_mult = np.nan
                block, header_since = [None, None], True
                if nm not in _SKIP:
                    claims.add(_period_claim(section_label, filed_year, filed_quarter))
                break
        if sec in _SKIP:
            if sec != "notes":
                # The lines above the first statement and the equity statement are never read for
                # amounts, but the spans they state describe the same filing.
                texts = [str(x) for x in v.iloc[i] if isinstance(x, str) and x.strip()]
                if texts and all(map(_says_period_only, texts)):
                    claims.add(_row_claim(texts, filed_year, filed_quarter, points=sec is None))
            continue
        cells = [str(x).strip() if pd.notna(x) else "" for x in v.iloc[i].tolist()]
        key = _header_key(label).removesuffix(":").rstrip()
        role = [_header_key(x) for x in cells]
        layout = _period_layout(role)
        texts = [x for x in role if x and np.isnan(tr_number(x))]
        if texts and not (key == "DONEM" and ccur is not None):
            # Columns already bound to the comparative period or to three months speak for themselves.
            bound = (scope_columns["CARI"] | scope_columns["ONCEKI"]) - {ccur} if ccur is not None and layout is None else set()
            free = [x for col, x in enumerate(role) if x and col not in bound and not _PERIOD_HEADER.fullmatch(x) and np.isnan(tr_number(x))]
            # A span printed in a value cell is a period whatever its row is called.
            values = [role[ccur]] if bound or (ccur is not None and layout is None) else role[1:]
            values = [x for x in values if x and np.isnan(tr_number(x)) and not _PERIOD_HEADER.fullmatch(x)]
            said = [x for x in values if _CLAIM_POINT.search(_plain_dates(x)) or _PERIOD_HINT.search(x)]
            # Judged on their own too: a date printed before a span must not hide it.
            spans = [x for x in values if _CLAIM_RANGE.search(_plain_dates(x)) or _CLAIM_SPAN.search(x)]
            if "conflict" in (_row_claim(said, filed_year, filed_quarter, points=True),
                              _row_claim(spans, filed_year, filed_quarter, points=False)):
                claims.add("conflict")
            if all(map(_says_period_only, free)) or any(re.match(r"(?:CARI|ONCEKI) DONEM\b", x) and _says_period_only(x) for x in free):
                claims.add(_row_claim(free, filed_year, filed_quarter, points=True))
            if table not in with_amounts and layout is None and (ccur is None or np.isnan(tr_number(role[ccur]))):
                # The statement's own heading: its title and the lines down to its first amount.
                words = _BALANCE_HEADING if sec == "balance" else _FLOW_HEADING if ccur is not None else re.compile("")
                lines = [_COMPARATIVE_PART.sub(" ", x).strip() for x in free]
                headings.setdefault((sec, table), []).extend(
                    x for x in lines if x and (words.search(x) or _says_period_only(x)) and not (sec == "balance" and _OTHER_DATES.search(x)))
        if before_scope is not None and (layout is None or layout[0] is None):
            raise ValueError("unbound legacy statement scope; expected an immediately adjacent period header")
        if layout is not None:
            new_cur, new_prev, new_scope_columns = layout
            # A declaration belongs to this period at this physical column.
            if new_cur != ccur:
                cur_scope = (i, "current")
                mult = np.nan
            if new_prev != cprev:
                prev_scope = (i, "previous")
                prev_mult = np.nan
            ccur, cprev = new_cur, new_prev
            header_since = True
            scope_columns = new_scope_columns
            preheader_clear = False
            if before_scope is not None:
                apply_scope(before_scope)
            if previous_unit is None:
                continue
            # This first period header names the physical cells of the immediately preceding declaration.
            # A declaration in an already active layout may never be rebound on a moved header.
            key, cells = "RAPORLAMA BIRIMI", previous_unit

        # Only a row label declares scope. The same words inside an ordinary item's Dipnot cell do not.
        if next((value for value in role if value), "") in _SCOPE_HEADERS:
            if ccur is None:
                if not preheader_clear:
                    raise ValueError("unbound legacy statement scope before a period header")
                pending_scope = cells
            else:
                apply_scope(cells)
            continue
        if key == "RAPORLAMA BIRIMI" and ccur is None:
            if previous_unit is not None:
                preheader_clear = False  # competing pre-header rows are not one unambiguous declaration
            if preheader_clear:
                pending = cells
            continue
        if key == "RAPORLAMA BIRIMI" and ccur is not None:
            mult = _unit_multiplier(cells[ccur])
            prev_mult = _unit_multiplier(cells[cprev]) if cprev is not None else np.nan
            for scope, scale in ((cur_scope, mult), (prev_scope, prev_mult)):
                if scope is not None:
                    if scope in declarations and declarations[scope] != scale:
                        conflicts.add(scope)
                    declarations[scope] = scale
            scales = [mult, prev_mult]
            if header_since:
                block, header_since = [(i, 0), (i, 1)], False
            else:
                contradictory |= {b for b, old, new in zip(block, declared, scales) if not np.array_equal(old, new, equal_nan=True)}
            declared = scales
            continue
        if key == "DONEM" and ccur is not None:
            claims.add(_period_claim(role[ccur], filed_year, filed_quarter))
            stated = _other_end(cells[ccur], filed_year, filed_quarter, column=True)
            if sec == "balance" and stated is not None:
                (other_date if stated else own_date).add(table)
                if stated:
                    other_period[table] = stated
            elif stated is False or (stated and _stated_dates(cells[ccur])[0]):
                flow_ends.append(stated)
        if key == "DONEM" and ccur is not None and sec in {"income", "cashflow", "comprehensive"}:
            for col, scope, prefix, year in ((ccur, cur_scope, "CARI", filed_year), (cprev, prev_scope, "ONCEKI", (filed_year or 0) - 1)):
                if col is not None and cells[col]:
                    period_text = _title_completed_period(cells[col], year, filed_quarter)
                    period_label = f"{prefix} DONEM {period_text}"
                    valid, window = _flow_window(period_label, prefix, year, filed_quarter)
                    if not valid:
                        invalid_periods.add(scope)
                    elif window:
                        explicit_windows[scope] = window
            continue
        if key in ("DONEM", "") or ccur is None:
            if ccur is None and any(not np.isnan(tr_number(x)) for x in cells[1:]):
                preheader_clear = False
            continue
        # A P&L distribution and an OCI distribution can contain exactly the
        # same parent label and amounts without being the same source row.
        if sec in {"income", "comprehensive"} and "DAGILIM" in key:
            allocation = i
        tokens = (v.iat[i, ccur], v.iat[i, cprev] if cprev is not None else None)
        # With keep_default_na=False blanks are "", whereas native Excel errors arrive as NaN.
        tokens = tuple("#EXCEL_ERROR" if isinstance(token, (float, np.floating)) and np.isnan(token) else token for token in tokens)
        raw = tuple(tr_number(token) for token in tokens)
        normalized = (raw[0] * mult, raw[1] * prev_mult)
        if not np.isnan(raw[0]):
            with_amounts.add(table)
        rows.append((sec, table, allocation, i, label, *normalized))
        unit_blocks.append(tuple(block))
        observations.append(((raw[0], normalized[0], mult, cur_scope, tokens[0]), (raw[1], normalized[1], prev_mult, prev_scope, tokens[1])))
    # A heading is judged as a whole: it may name the comparative period or the last quarter on a line of its own.
    for (section, table), texts in headings.items():
        if section == "balance":
            ends = [end for x in texts if (end := _other_end(x, filed_year, filed_quarter)) is not None]
            if ends and table not in own_date | other_date:
                if all(ends):
                    other_period[table] = ends[0]
                else:
                    own_date.add(table)
        elif _names_own_span(texts, filed_year, filed_quarter) is False:
            other_period[table] = "another span"
            claims.add("conflict")
        elif any(_other_end(x, filed_year, filed_quarter) is False for x in texts):
            # Dates only: "6 Aylık" fits a special fiscal year as well.
            flow_ends.append(False)
    if flow_ends and all(flow_ends):
        # Every dated flow statement ends in another month. A balance sheet without a date shares it.
        for table in {row[1] for row in rows if row[0] == "balance"} - own_date:
            other_period.setdefault(table, flow_ends[0])
    _drop_other_periods(rows, observations, other_period, own_date - other_date, conflicts, explicit_windows, invalid_periods)
    if any(blocks[j] in contradictory and not np.isnan(record[j][0]) for record, blocks in zip(observations, unit_blocks) for j in (0, 1)):
        warnings.warn("contradictory reporting units for one legacy value column; its amounts left missing", UserWarning, stacklevel=2)
    d = pd.DataFrame(rows, columns=["section", "_table", "_allocation", "row", "label", "current", "previous"])
    for j, (amount, status) in enumerate(zip(_EVIDENCE[::2], _EVIDENCE[1::2])):
        invalid = [r[j][3] in invalid_periods for r in observations]
        side = ("current", "previous")[j]
        d.loc[invalid, side] = np.nan
        d.loc[[blocks[j] in contradictory for blocks in unit_blocks], side] = np.nan
        d[f"{side}_flow_interval"] = [None if bad else explicit_windows.get(record[j][3]) for record, bad in zip(observations, invalid)]
        checked = [(np.nan, "unverified_period") if scope in invalid_periods and not np.isnan(raw) else
                   _tl_observation(raw, value, np.isfinite(scale) and scope not in conflicts, token=token)
                   for record in observations for raw, value, scale, scope, token in (record[j],)]
        d[amount] = [value for value, _ in checked]
        d[status] = pd.Series([state for _, state in checked], index=d.index, dtype="object")
        if len(d):
            # Mark all ambiguous copies before the historical template dedup drops empty rows.
            by = [d["_table"], d["_allocation"], d.label]
            counts = d[amount].groupby(by).transform("nunique")
            uncertain = (~d[status].isin(["ok", "missing"])).groupby(by).transform("any")
            bad_period = d[status].eq("unverified_period").groupby(by).transform("any")
            malformed = d[status].eq("unparseable").groupby(by).transform("any")
            conflict = counts.gt(1) | (counts.gt(0) & uncertain)
            d.loc[conflict, [amount, status]] = [np.nan, "conflict"]
            d.loc[uncertain & counts.eq(0), status] = "unverified_unit"
            d.loc[malformed & counts.eq(0), status] = "unparseable"
            d.loc[bad_period & counts.eq(0), status] = "unverified_period"
    # The long table and the historical 2008 backfill carry the current filing's single scope.
    # Mixed or incompatible comparative declarations cannot be attached to that identity.
    if previous_scopes and previous_scopes != current_scopes:
        warnings.warn("previous statement scope is incompatible or mixed; comparative amounts left missing",
                      UserWarning, stacklevel=2)
        d["previous"] = np.nan
        d["verified_previous_tl"] = np.nan
        d.loc[[not np.isnan(record[1][0]) for record in observations], "previous_tl_status"] = "unverified_scope"
    d = _repeated_statements(d, observations)
    # the same line can appear in repeated empty template blocks: keep the filled one
    filled_mask = d[["current", "previous"]].notna().any(axis=1)
    # Once a distribution opens, even a blank nonmember row can end it.
    # Deduping across those rows could attach an OCI amount to P&L.
    d["_dedup_group"] = d["_allocation"].where(d["_allocation"].eq(0), d.row)
    identity = ["section", "_dedup_group", "label"]
    has_filled = filled_mask.groupby([d[col] for col in identity]).transform("any")
    d = d.loc[filled_mask | ~has_filled].drop_duplicates([*identity, "current", "previous"]).sort_values(["section", "row"])
    for k, x in meta.items():
        d[k] = x
    d["quarter"] = PERIOD_TO_QUARTER.get(meta["period"]) if meta["period"] else None
    d["statement_type"] = statement_scope(next(iter(current_scopes), None))
    d["source_file"] = file_name
    # One filing-level fact, never an amount-level one: a contradiction anywhere outranks a date elsewhere.
    d["filing_period_evidence"] = "conflict" if "conflict" in claims else "dated" if "dated" in claims else "title_only"
    return d[COLUMNS].reset_index(drop=True)
