"""Synthetic fixtures that mimic the real file formats (no redistributed data)."""
from __future__ import annotations

import io
import zipfile

import pytest
from openpyxl import Workbook

CSV_BULLETIN = (
    "İŞLEM KODU;ÖNCEKİ KAPANIŞ FİYATI;AÇILIŞ FİYATI;EN DÜŞÜK FİYAT;EN YÜKSEK FİYAT;KAPANIŞ FİYATI;A.O.F;"
    "TOPLAM İŞLEM HACMİ;TOPLAM İŞLEM ADEDİ;ÖZSERMAYE HALİ;REFERANS FİYAT;BIST 100 ENDEKS;PAZAR\n"
    "TRADE CODE;PREVIOUS CLOSE;OPEN;LOW;HIGH;CLOSE;VWAP;VALUE;VOLUME;CA;REF;BIST100;MARKET\n"
    "AAAAA.E;10,00;10,10;9,90;10,50;10,40;10,25;1000000;97560;;10,00;1;YILDIZ\n"
    "BBBBB.E;5,00;5,00;4,80;5,10;4,90;4,95;20000;4040;BEDELSIZ;5,00;0;ANA\n"
    "AAAAA.F1;1,00;1,00;1,00;1,00;1,00;1,00;10;10;;1,00;0;FON\n"
)


def zip_bytes(name: str, content: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, content)
    return buf.getvalue()


def xlsx_bytes(rows: list[list], sheet: str = "Sheet1") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def csv_bulletin_zip(tmp_path):
    p = tmp_path / "thb202001021.zip"
    p.write_bytes(zip_bytes("thb202001021.csv", CSV_BULLETIN.encode("utf-8")))
    return p


@pytest.fixture
def excel_bulletin_zip(tmp_path):
    rows = [
        ["BORSA İSTANBUL GÜNLÜK BÜLTEN"],
        [],
        ["İŞLEM KODU", "ÖNCEKİ KAPANIŞ", "AÇILIŞ FİYATI", "EN DÜŞÜK", "EN YÜKSEK", "KAPANIŞ FİYATI",
         "AĞIRLIKLI ORTALAMA FİYAT", "TOPLAM İŞLEM HACMİ", "TOPLAM İŞLEM MİKTARI"],
        ["CCCCC.E", 2.5, 2.5, 2.4, 2.6, 2.55, 2.52, 50000, 19841],
        ["toplam", None, None, None, None, None, None, None, None],
    ]
    p = tmp_path / "thb201003152.zip"
    p.write_bytes(zip_bytes("thb201003152.xls", xlsx_bytes(rows, "ULUSAL")))
    return p


def legacy_rows(code="ABCDE", year=2009, period="3 Aylık", published="30.04.2009 18:01:02", unit="TL"):
    """Rows of a minimal legacy MT_*.xls statement (balance, income, cash flow)."""
    hdr = f"ÖRNEK SANAYİ A.Ş. / {code} , {year}/{period} [Konsolide] {published}"
    return [
        [hdr],
        ["Bilanço", None, None, None],
        [None, "Cari Dönem", "Önceki Dönem"],
        ["Finansal Tablo Türü", "Konsolide", "Konsolide"],
        ["Raporlama Birimi", unit, unit],
        ["DÖNEN VARLIKLAR", 400, 300],
        ["Nakit ve Benzerleri", 100, 80],
        ["TOPLAM VARLIKLAR", 1000, 900],
        ["KISA VADELİ YÜKÜMLÜLÜKLER", 250, 200],
        ["Finansal Borçlar", 120, 100],
        ["Dönem Karı Vergi Yükümlülüğü", 5, 4],
        ["UZUN VADELİ YÜKÜMLÜLÜKLER", 150, 150],
        ["Finansal Borçlar", 140, 150],
        ["Ö Z K A Y N A K L A R", 600, 550],
        ["ANA ORTAKLIĞA AİT ÖZKAYNAKLAR", 580, 530],
        ["Ödenmiş Sermaye", 100, 100],
        ["AZINLIK PAYLARI", 20, 20],
        ["Gelir Tablosu", None, None, None],
        [None, "Cari Dönem", "Önceki Dönem"],
        ["Raporlama Birimi", unit, unit],
        ["Satış Gelirleri", 500, 450],
        ["BRÜT KAR (ZARAR)", 150, 130],
        ["SÜRDÜRÜLEN FAALİYETLER VERGİ ÖNCESİ KARI (ZARARI)", 60, 50],
        ["DÖNEM KARI (ZARARI)", 50, 40],
        ["Dönem Karının Dağılımı", None, None],
        ["Ana Ortaklık Payları", 45, 36],
        ["Nakit Akış Tablosu", None, None, None],
        [None, "Cari Dönem", "Önceki Dönem"],
        ["Raporlama Birimi", unit, unit],
        ["Amortisman Giderleri", 30, 25],
        ["İşletme Sermayesinde Gerçekleşen Değişimler", -10, 5],
        ["Maddi ve Maddi Olmayan Duran Varlık Alımları", -70, -60],
        ["Ödenen Temettüler", -20, -15],
    ]


@pytest.fixture
def legacy_xlsx():
    return xlsx_bytes(legacy_rows())


HTML_STATEMENT = """<html><body><table>
<tr><td>Sunum Para Birimi</td><td>1.000 TL</td></tr>
<tr><td>Finansal Tablo Niteliği</td><td>Konsolide</td></tr>
<tr><td></td><td>Finansal Durum Tablosu (Bilanço)</td></tr>
<tr><td></td><td>Kalem</td><td>Dipnot</td><td>Cari Dönem 31.03.2019</td><td>Önceki Dönem 31.12.2018</td></tr>
<tr><td></td><td>TOPLAM DÖNEN VARLIKLAR</td><td></td><td>400</td><td>300</td></tr>
<tr><td></td><td>Nakit ve Nakit Benzerleri</td><td>5</td><td>100</td><td>80</td></tr>
<tr><td></td><td>TOPLAM VARLIKLAR</td><td></td><td>1.000</td><td>900</td></tr>
<tr><td></td><td>Kısa Vadeli Borçlanmalar</td><td>7</td><td>120</td><td>100</td></tr>
<tr><td></td><td>Dönem Karı Vergi Yükümlülüğü</td><td></td><td>5</td><td>4</td></tr>
<tr><td></td><td>TOPLAM KISA VADELİ YÜKÜMLÜLÜKLER</td><td></td><td>250</td><td>200</td></tr>
<tr><td></td><td>Uzun Vadeli Borçlanmalar</td><td>7</td><td>140</td><td>150</td></tr>
<tr><td></td><td>TOPLAM UZUN VADELİ YÜKÜMLÜLÜKLER</td><td></td><td>150</td><td>150</td></tr>
<tr><td></td><td>Ana Ortaklığa Ait Özkaynaklar</td><td></td><td>580</td><td>530</td></tr>
<tr><td></td><td>Ödenmiş Sermaye</td><td></td><td>100</td><td>100</td></tr>
<tr><td></td><td>Kontrol Gücü Olmayan Paylar</td><td></td><td>20</td><td>20</td></tr>
<tr><td></td><td>TOPLAM ÖZKAYNAKLAR</td><td></td><td>600</td><td>550</td></tr>
<tr><td></td><td>Kar veya Zarar Tablosu</td></tr>
<tr><td></td><td>Hasılat</td><td>18</td><td>500</td><td>450</td><td>500</td><td>450</td></tr>
<tr><td></td><td>BRÜT KAR (ZARAR)</td><td></td><td>150</td><td>130</td><td>150</td><td>130</td></tr>
<tr><td></td><td>SÜRDÜRÜLEN FAALİYETLER VERGİ ÖNCESİ KARI (ZARARI)</td><td></td><td>60</td><td>50</td><td>60</td><td>50</td></tr>
<tr><td></td><td>DÖNEM KARI (ZARARI)</td><td></td><td>50</td><td>40</td><td>50</td><td>40</td></tr>
<tr><td></td><td>Dönem Karının (Zararının) Dağılımı</td><td></td><td></td><td></td></tr>
<tr><td></td><td>Ana Ortaklık Payları</td><td></td><td>45</td><td>36</td><td>45</td><td>36</td></tr>
<tr><td></td><td>Nakit Akış Tablosu (Dolaylı Yöntem)</td></tr>
<tr><td></td><td>Amortisman ve İtfa Gideriyle İlgili Düzeltmeler</td><td></td><td>30</td><td>25</td></tr>
<tr><td></td><td>İşletme Sermayesinde Gerçekleşen Değişimler</td><td></td><td>(10)</td><td>5</td></tr>
<tr><td></td><td>Maddi ve Maddi Olmayan Duran Varlıkların Alımından Kaynaklanan Nakit Çıkışları</td><td></td><td>(70)</td><td>(60)</td></tr>
<tr><td></td><td>Ödenen Temettüler</td><td></td><td>(20)</td><td>(15)</td></tr>
<tr><td></td><td>Özkaynaklar Değişim Tablosu</td></tr>
<tr><td></td><td>Ödenmiş Sermaye</td><td></td><td>999</td><td>999</td></tr>
</table></body></html>"""


@pytest.fixture
def html_statement():
    return HTML_STATEMENT.encode("utf-8")
