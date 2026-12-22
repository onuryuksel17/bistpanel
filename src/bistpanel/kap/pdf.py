"""Statements that exist only as PDFs (e.g. missing from KAP bulk downloads), including scanned ones.

Requires the command-line tools ``pdftotext``, ``pdftoppm``, ``pdfinfo`` (poppler) and, for scanned
pages, ``tesseract`` with the Turkish language data (``tur``). Text pages are read with
``pdftotext -layout``; pages with almost no text are rendered at 300 dpi and OCR'd.

This is the least robust part of the package: layouts differ between auditors. Values are taken
from the numeric tokens at the end of each line; in income statements with four value columns the
first two (YTD current, YTD previous) are used. Always sanity-check the output, e.g. that total
assets equal total liabilities plus equity.
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile

import numpy as np
import pandas as pd

from .._text import ascii_upper, norm_label, tr_number, tr_upper
from .items import extract

CANONICAL = [
    "TOPLAM VARLIKLAR", "TOPLAM DÖNEN VARLIKLAR", "TOPLAM KISA VADELİ YÜKÜMLÜLÜKLER", "TOPLAM UZUN VADELİ YÜKÜMLÜLÜKLER",
    "Nakit ve Nakit Benzerleri", "Kısa Vadeli Borçlanmalar", "Uzun Vadeli Borçlanmalar",
    "Uzun Vadeli Borçlanmaların Kısa Vadeli Kısımları", "Diğer Finansal Yükümlülükler", "Dönem Karı Vergi Yükümlülüğü",
    "Ana Ortaklığa Ait Özkaynaklar", "TOPLAM ÖZKAYNAKLAR", "Kontrol Gücü Olmayan Paylar",
    "Geçmiş Yıllar Karları veya Zararları", "Net Dönem Karı veya Zararı", "Ödenmiş Sermaye", "Maddi Duran Varlıklar",
    "Maddi Olmayan Duran Varlıklar", "Hasılat", "BRÜT KAR (ZARAR)", "TİCARİ FAALİYETLERDEN BRÜT KAR (ZARAR)",
    "SÜRDÜRÜLEN FAALİYETLER VERGİ ÖNCESİ KARI (ZARARI)", "DÖNEM KARI (ZARARI)", "Dönem Karının (Zararının) Dağılımı",
    "Ana Ortaklık Payları", "Finansman Gelirleri", "Finansman Giderleri", "İşletme Sermayesinde Gerçekleşen Değişimler",
]
_CANON = {tr_upper(c): c for c in CANONICAL}
# Identify numeric *slots* before conversion so an invalid first amount does not
# shift the next period left. Only the shared parser decides whether it is a number.
_NUM = re.compile(r"(?:[+()\-−–—.,\d]+(?:[eE][+-]?\d+)?|[-+]?(?:inf(?:inity)?|nan)|true|false|n/a)", re.I)
_PDF_TL = re.compile(r"(?:(BIN|1\.000|1000|MILYON|1\.000\.000|1000000) )?(?:TL|TRY|TURK LIRASI)")
_CURRENCY = re.compile(r"\b(?:TL|TRY|TURK LIRASI|USD|EUR|GBP|JPY|CHF|DOLAR[I]?|EURO|AVRO|STERLIN)\b|[$€£¥]")


def _unit_header(line):
    """None: not a declaration. NaN: a declaration whose currency/scale is not proved."""
    text = ascii_upper(line)
    if not text:
        return None
    metadata = re.fullmatch(r"(?:SUNUM PARA BIRIMI|RAPORLAMA BIRIMI|PARA BIRIMI)(?:\s*:\s*|\s+|$)(.*)", text)
    if metadata:
        token = metadata[1].strip()
        if token.startswith("(") and token.endswith(")"):
            token = token[1:-1].strip()
    elif text.startswith("(") and text.endswith(")"):
        candidate = text[1:-1].strip()
        if not (_CURRENCY.search(candidate) or re.match(r"(?:BIN|MILYON|MILYAR|1[.\d]* )", candidate)
                or re.fullmatch(r"[A-Z]{3}", candidate)):
            return None
        token = candidate
    elif "TABLO" in text and (suffix := re.search(r"\(([^()]*)\)\s*$", text)) and _CURRENCY.search(suffix[1]):
        token = suffix[1]
        if _CURRENCY.search(text[:suffix.start()]):
            return np.nan  # competing declarations in one title
    elif (_PDF_TL.fullmatch(text) or re.fullmatch(r"(?:(?:BIN|MILYON) )?(?:USD|EUR|GBP|JPY|CHF)", text)):
        token = text
    elif text.startswith(("TUTARLAR ", "TUTARLAR,", "AKSI BELIRTILMEDIKCE ")) and _CURRENCY.search(text):
        # Free-form wording is not evidence for a scale. Do not reuse a previous header.
        return np.nan
    else:
        return None
    match = _PDF_TL.fullmatch(token.strip())
    if not match:
        return np.nan
    return {None: 1., "BIN": 1e3, "1.000": 1e3, "1000": 1e3, "MILYON": 1e6, "1.000.000": 1e6, "1000000": 1e6}[match[1]]


def tools_available() -> dict[str, bool]:
    """Which external tools are on PATH."""
    return {t: shutil.which(t) is not None for t in ("pdftotext", "pdftoppm", "pdfinfo", "tesseract")}


def get_text(path: str, max_pages: int = 20, ocr_lang: str = "tur") -> str:
    """Text of the first ``max_pages`` pages; pages with < 300 characters are OCR'd."""
    pages = []
    n_pages = None
    with tempfile.TemporaryDirectory() as tmp:
        for pg in range(1, max_pages + 1):
            t = subprocess.run(["pdftotext", "-layout", "-f", str(pg), "-l", str(pg), path, "-"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
            if not t and pg > 1:
                if n_pages is None:
                    info = subprocess.run(["pdfinfo", path], capture_output=True, text=True, errors="replace").stdout
                    m = re.search(r"Pages:\s+(\d+)", info)
                    n_pages = int(m.group(1)) if m else 0
                if pg > n_pages:
                    break
            if len(t.strip()) < 300 and shutil.which("tesseract"):
                img = os.path.join(tmp, f"p{pg}")
                subprocess.run(["pdftoppm", "-r", "300", "-f", str(pg), "-l", str(pg), "-gray", "-png", path, img],
                               capture_output=True)
                ims = sorted(glob.glob(img + "*.png"))
                if ims:
                    t = subprocess.run(["tesseract", ims[0], "stdout", "-l", ocr_lang, "--psm", "6"],
                                       capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
            pages.append(t)
    return "\n".join(pages)


def parse_text(txt: str) -> pd.DataFrame:
    """Parse statement text (as returned by :func:`get_text`) into lines: section, row, label, current, previous."""
    sec = None
    mult = np.nan
    rows = []
    pending = ""
    in_distribution = False
    for i, line in enumerate(txt.splitlines()):
        U = tr_upper(line)
        declared = _unit_header(line)
        title = line.strip()
        if declared is not None:
            mult = declared
            pending = ""
            if "TABLO" not in U:
                continue
            title = re.sub(r"\s*\([^()]*\)\s*$", "", title)
        is_title = title == tr_upper(title) and len(title) < 90  # titles are upper-case
        if "DİPNOTLAR" in U and "FİNANSAL TABLOLARA" in U and sum(r[0] == "cashflow" for r in rows) >= 5:
            break
        if "İŞLETME FAALİYETLERİNDEN NAKİT AKIŞ" in U and sec != "cashflow" and not any(r[0] == "cashflow" for r in rows):
            sec = "cashflow"
        if not is_title and sec is None:
            continue
        if is_title and "FİNANSAL DURUM TABLO" in U:
            sec, pending, in_distribution = "balance", "", False
            continue
        if is_title and "KAR VEYA ZARAR" in U and "TABLO" in U and "DİĞER KAPSAMLI" not in U:
            sec = "income"
            in_distribution = False
            pending = ""
            continue
        if (is_title and "DİĞER KAPSAMLI GELİR TABLO" in U) or "ÖZKAYNAKLAR DEĞİŞİM" in U or "ÖZKAYNAK DEĞİŞİM" in U:
            sec, pending, in_distribution = None, "", False
            continue
        if is_title and "NAKİT AKIŞ TABLO" in U:
            sec, pending, in_distribution = "cashflow", "", False
            continue
        if sec is None or not line.strip():
            continue
        toks = line.split()
        vals: list[str] = []
        while toks and _NUM.fullmatch(toks[-1]):
            vals.insert(0, toks.pop())
        label = " ".join(toks).strip()
        if not vals:
            key = ascii_upper(norm_label(label))
            if sec == "income" and ("DAGILIM" in key or (in_distribution and key not in {
                "ANA ORTAKLIK PAYLARI", "KONTROL GUCU OLMAYAN PAYLAR", "AZINLIK PAYLARI", "ANA ORTAKLIK DISI PAYLAR",
            })):
                # Retain provenance and explicit boundaries without fabricating numeric values.
                rows.append((sec, i, label, np.nan, np.nan))
                in_distribution = "DAGILIM" in key
            pending = label
            continue
        if not label and pending:  # multi-line label whose values moved to the next line
            label = pending
        pending = ""
        if not label or re.match(r"^(Dipnot|Referansları|\d{4})", label):
            continue
        if sec == "income" and len(vals) >= 4:
            cur, prev = vals[-4], vals[-3]
        elif len(vals) >= 2:
            cur, prev = vals[-2], vals[-1]
        else:
            cur, prev = vals[-1], None
        lab = norm_label(label)
        lab = _CANON.get(tr_upper(lab), lab)
        rows.append((sec, i, lab, tr_number(cur) * mult, tr_number(prev) * mult))
    return pd.DataFrame(rows, columns=["section", "row", "label", "current", "previous"])


def parse_pdf(path: str, code: str, year: int, quarter: int) -> dict:
    """Standard items (see :data:`bistpanel.kap.items.ITEMS`) from one PDF statement."""
    d = parse_text(get_text(path))
    return dict(code=code, year=year, quarter=quarter, source="kap_pdf", published="", statement_type="pdf",
                source_file=os.path.basename(path), **extract(d, "current"))
