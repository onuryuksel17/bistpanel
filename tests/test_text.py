import math

import pytest

from bistpanel._text import ascii_upper, norm_label, tr_number, tr_upper


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1.234.567,89", 1234567.89),
        ("(1.234)", -1234.0),
        ("-12,5", -12.5),
        ("−8", -8.0),
        ("−1.234,50", -1234.5),
        ("12,5", 12.5),
        ("1234", 1234.0),
        ("1.234", 1234.0),
        (3.5, 3.5),
        (7, 7.0),
    ],
)
def test_tr_number(raw, expected):
    assert tr_number(raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", ["", "-", None, "abc", "nan", "−", "−−8", "8−1", "–8", "—8", "(−8)"])
def test_tr_number_missing(raw):
    assert math.isnan(tr_number(raw))


def test_tr_upper_dotted_i():
    assert tr_upper("dönen varlıklar") == "DÖNEN VARLIKLAR"
    assert tr_upper("işletme") == "İŞLETME"


def test_ascii_upper_and_norm_label():
    assert ascii_upper("Kapanış  Fiyatı\n") == "KAPANIS FIYATI"
    assert norm_label("  - Ödenmiş   Sermaye ") == "Ödenmiş Sermaye"
