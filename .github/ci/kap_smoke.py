"""Installed-package KAP smoke: invented filings and hand-calculated expectations only.

Run in a fresh directory with the installed venv interpreter (-I) and its console script.
xlwt is a smoke-only dependency used to generate a genuine legacy BIFF8 workbook.
"""
from __future__ import annotations

import io
import subprocess
import sys
from html import escape
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import xlrd
import xlwt

import bistpanel
from bistpanel.kap.items import ITEMS


def run(cli, *args):
    subprocess.run([str(cli), *map(str, args)], check=True)


def legacy_bytes():
    periods = (None, "Cari Dönem", "Önceki Dönem")
    rows = [
        ("SENTETİK / LGC , 2024/3 Aylık [Konsolide] 20.04.2024 16:00:00",),
        ("Bilanço",), periods, ("Finansal Tablo Türü", "Konsolide", "Konsolide"),
        ("Raporlama Birimi", "Bin TL", "Milyon TL"), ("TOPLAM VARLIKLAR", 2, 3),
        ("Gelir Tablosu",), periods, ("Satış Gelirleri", 5, 7),  # neither old scale may survive
        ("Nakit Akış Tablosu",), periods, ("Raporlama Birimi", "Bin USD", "TL"),
        ("Amortisman Giderleri", 11, 13),  # current FX, prior TRY
    ]
    book = xlwt.Workbook()
    sheet = book.add_sheet("synthetic")
    for i, cells in enumerate(rows):
        for j, value in enumerate(cells):
            if value is not None:
                sheet.write(i, j, value)
    buf = io.BytesIO()
    book.save(buf)
    data = buf.getvalue()
    assert xlrd.open_workbook(file_contents=data).biff_version == 80
    return data


def html_table(title, label, unit, values):
    rows = [("", title), ("Sunum Para Birimi", unit), ("", label, "", *values)]
    return "<table>" + "".join("<tr>" + "".join(f"<td>{escape(x)}</td>" for x in row) + "</tr>" for row in rows) + "</table>"


def chain(cli, kind, documents):
    folder = Path(kind)
    folder.mkdir()
    with ZipFile(folder / "synthetic.zip", "w") as archive:
        for name, data in documents.items():
            archive.writestr(name, data)
    lines, items, panel = (folder / (name + ".parquet") for name in ("lines", "items", "panel"))
    run(cli, "kap-parse", folder, "--kind", kind, "-o", lines)
    run(cli, "kap-items", lines, "--kind", kind, "-o", items)
    run(cli, "panel", items, "-o", panel)
    return pd.read_parquet(lines), pd.read_parquet(items), pd.read_parquet(panel)


def parser_controls(cli):
    lines, items, panel = chain(cli, "legacy", {"MT_LGC.xls": legacy_bytes()})
    rows = lines.set_index("label")[["current", "previous"]]
    assert rows.loc["TOPLAM VARLIKLAR"].tolist() == [2_000, 3_000_000]
    assert rows.loc["Satış Gelirleri"].isna().all()
    assert pd.isna(rows.loc["Amortisman Giderleri", "current"]) and rows.loc["Amortisman Giderleri", "previous"] == 13
    assert items.total_assets.item() == panel.total_assets.item() == 2_000
    assert pd.isna(items.ytd_revenue.item()) and pd.isna(panel.q_revenue.item())

    # Two units on different physical tables; both directions of FX leakage.
    cases = [("SCALE", "Bin TL", "Milyon TL", 1_000, 1_000_000),
             ("TLFX", "Bin TL", "USD", 1_000, None), ("FXTL", "Bin USD", "TL", None, 1)]
    docs = {}
    for i, (code, first, second, _, _) in enumerate(cases, 101):
        a = html_table("Finansal Durum Tablosu", "TOPLAM VARLIKLAR", first, ["2", "3", "0", "(4)"])
        b = html_table("Kar veya Zarar Tablosu", "Hasılat", second, ["7", "8", "0", "(9)"])
        docs[f"{code}_{i}_2024_1.xls"] = ("<html><body>" + a + b + "</body></html>").encode("utf-8")
    lines, items, panel = chain(cli, "html", docs)
    rows = lines.set_index(["codes", "label"], verify_integrity=True)
    fields = ["current", "previous", "current_3m", "previous_3m", "unit"]
    for code, _, _, sc_a, sc_b in cases:
        for label, raw, scale in [("TOPLAM VARLIKLAR", [2, 3, 0, -4], sc_a), ("Hasılat", [7, 8, 0, -9], sc_b)]:
            actual = rows.loc[(code, label), fields]
            if scale is None:
                assert actual.isna().all(), (code, label, actual)
            else:
                assert actual.tolist() == [*(v * scale for v in raw), scale], (code, label, actual)
    by = items.set_index("code", verify_integrity=True)
    assert by.loc["SCALE", ["total_assets", "ytd_revenue"]].tolist() == [2_000, 7_000_000]
    assert pd.isna(by.at["TLFX", "ytd_revenue"]) and pd.isna(by.at["FXTL", "total_assets"])
    by = panel.set_index("code", verify_integrity=True)
    assert set(by.index) == {"SCALE", "TLFX"}  # unproved assets cannot enter the panel
    assert by.at["SCALE", "total_assets"] == 2_000 and by.at["SCALE", "q_revenue"] == 7_000_000
    assert pd.isna(by.at["TLFX", "q_revenue"])


def filing(code, nid, year, q, end, published, revenue, **changes):
    # These are supplied *synthetic* evidence fields, not inferred by a KAP parser.
    return {**dict.fromkeys(ITEMS, float("nan")), "code": code, "year": year, "quarter": q,
            "source": "kap_html", "source_file": f"{code}_{nid}", "notification_id": nid,
            "statement_type": "Konsolide", "published": published,
            "period_start": f"{year}-01-01", "period_end": end, "measurement_basis": "TRY:nominal",
            "comparison_scope": f"{code}:perimeter-A", "comparison_ref": f"fiction-{nid}#note",
            "total_assets": 200., "ytd_revenue": revenue, **changes}


def panel_controls(cli):
    a = filing("WHOLE", 201, 2024, 1, "2024-03-31", "19.04.2024 10:00:01", 7., cash=9., total_assets=100.)
    b = filing("WHOLE", 202, 2024, 1, "2024-03-31", "19.04.2024 10:00:02", float("nan"))
    rows = [b, a]  # deliberately not in publication order
    for code, start, comparable in [("PROOF", 301, True), ("MISMATCH", 401, False)]:
        rows.extend([
            filing(code, start, 2023, 1, "2023-03-31", "28.04.2023 13:00:00", 100.),
            filing(code, start + 1, 2023, 4, "2023-12-31", "28.02.2024 13:00:00", 500.,
                   comparison_ref="fiction-fy#note" if comparable else ""),  # missing FY proof invalidates fallback TTM
            filing(code, start + 2, 2024, 1, "2024-03-31", "28.04.2024 13:00:00", 130.),
        ])
    for code, start, comparable in [("QPROOF", 501, True), ("QMISMATCH", 601, False)]:
        rows.extend([
            filing(code, start, 2024, 1, "2024-03-31", "01.07.2024 18:00:00", 120. if comparable else 100.,
                   measurement_basis="TRY:2024-06-30" if comparable else "TRY:2024-03-31"),
            filing(code, start + 1, 2024, 2, "2024-06-30", "28.07.2024 13:00:00", 260., measurement_basis="TRY:2024-06-30"),
        ])
    source, out = Path("invented-items.parquet"), Path("verified-panel.parquet")
    pd.DataFrame(rows).to_parquet(source, index=False)
    run(cli, "panel", source, "-o", out)
    p = pd.read_parquet(out).set_index(["code", "year", "quarter"], verify_integrity=True)
    winner = p.loc[("WHOLE", 2024, 1)]
    assert winner.total_assets == 200 and pd.isna(winner.cash) and pd.isna(winner.q_revenue)
    assert p.at[("QPROOF", 2024, 2), "q_revenue"] == 140  # 260 - 120
    assert pd.isna(p.at[("QMISMATCH", 2024, 2), "q_revenue"])  # not 260 - 100
    assert p.at[("PROOF", 2023, 4), "ttm_revenue"] == p.at[("MISMATCH", 2023, 4), "ttm_revenue"] == 500  # directly reported FY
    assert p.at[("PROOF", 2024, 1), "ttm_revenue"] == 530  # 130 + 500 - 100
    assert pd.isna(p.at[("MISMATCH", 2024, 1), "ttm_revenue"])

    # Different reporting scopes cannot be elected as revisions of a single filing.
    pd.DataFrame([a, {**b, "statement_type": "Solo"}]).to_parquet(source, index=False)
    rejected = Path("ambiguous.parquet")
    res = subprocess.run([str(cli), "panel", str(source), "-o", str(rejected)], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode != 0 and "ambiguous filings" in res.stderr and not rejected.exists(), res.stderr


if __name__ == "__main__":
    assert Path(bistpanel.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), bistpanel.__file__
    cli = Path(sys.argv[1]).resolve(strict=True)
    assert cli.is_relative_to(Path(sys.prefix).resolve()), cli
    parser_controls(cli)
    panel_controls(cli)
    print("Installed KAP smoke passed: BIFF8/HTML CLI chains; A0-c/D3/D1/D2; Q2=140, FY=500, TTM=530")
