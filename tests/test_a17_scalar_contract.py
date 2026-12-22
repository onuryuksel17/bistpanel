"""A17: shared Turkish scalar vocabulary; only synthetic values."""
import unicodedata

import numpy as np
import pandas as pd
import pytest

from bistpanel import _text
from bistpanel.kap import items


@pytest.mark.parametrize("token", ["(-8)", "(−8)", "((8))", "(+8)", "(8", "8)", "—8", "--8", "inf", "Infinity", "-inf", "nan",
                                   True, False, np.bool_(True), float("inf"), float("-inf"), "1..2,4", "1_3"])
def test_invalid_amounts_are_not_numbers(token):
    assert pd.isna(_text.tr_number(token))


@pytest.mark.parametrize("token, expected", [("(8)", -8), ("-8", -8), ("−8", -8), ("1.234,50", 1234.5),
                                              ("(1.234,50)", -1234.5), (0, 0), (np.int32(8), 8)])
def test_valid_amounts_and_zero(token, expected):
    assert _text.tr_number(token) == expected


@pytest.mark.parametrize("token", ["X", "(-8)", "(−8)", "inf", "nan", True, np.inf])
def test_filled_invalid_cell_is_not_missing(token):
    amount, state = items._tl_observation(np.nan, np.nan, True, token=token)
    assert pd.isna(amount) and state == "unparseable"


@pytest.mark.parametrize("token", [None, np.nan, pd.NA, " ", "-"])
def test_empty_cell_and_literal_dash_stay_missing(token):
    amount, state = items._tl_observation(np.nan, np.nan, True, token=token)
    assert pd.isna(amount) and state == "missing"


@pytest.mark.parametrize("raw, expected", [
    ("Konsolide", "consolidated"), ("Consolidated", "consolidated"), (" GROUP ", "consolidated"),
    ("Solo", "solo"), ("Konsolide Olmayan", "solo"), ("NON-CONSOLIDATED", "solo"),
    ("bireysel", "solo"), ("konsolide değil", "solo"), ("separate", "solo"), ("standalone", "solo"),
    (None, None), ("unknown", None), ("group and solo", None),
])
def test_closed_scope_vocabulary(raw, expected):
    assert _text.statement_scope(raw) == expected


def test_decomposed_turkish_labels_equal_composed_ones():
    label = "KISA VADELİ YÜKÜMLÜLÜKLER"
    nfd = unicodedata.normalize("NFD", label)
    assert _text.ascii_upper(nfd) == _text.ascii_upper(label)
    assert _text.norm_label(nfd) == _text.norm_label(label)
