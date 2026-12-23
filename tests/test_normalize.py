from decimal import Decimal as D

import pytest

from docint.extract_rules import numbers_in
from docint.normalize import find_currency, invoice_key, parse_date, parse_number


@pytest.mark.parametrize("s,want", [("1,234.50", "1234.50"), ("1.234,50", "1234.50"), ("1 234,50", "1234.50"), ("1,23,456.00", "123456.00"), ("$5", "5.00"),
                                    ("(12.00)", "-12.00"), ("1,234", "1234.00"), ("0,5", "0.50"), ("BDT 99.10", "99.10"), ("12.535.12", "12535.12"), ("1'000.00", "1000.00")])
def test_numbers(s, want):
    assert parse_number(s) == D(want)


@pytest.mark.parametrize("s", ["", "abc", "12a", "1.2.3", "--", None, float("nan"), True])
def test_not_numbers(s):
    assert parse_number(s) is None


def test_truncated_ocr_numbers_are_rejected_not_shortened():
    assert numbers_in("T4 167.10") == []
    assert numbers_in("S,801.22") == []
    assert numbers_in("37 424,56")[-1][0] == D("37424.56")
    assert numbers_in("VAT (7.5%) 36, 762.94")[-1][0] == D("36762.94")


@pytest.mark.parametrize("s,want,amb", [("2026-03-04", "2026-03-04", False), ("4 March 2026", "2026-03-04", False), ("March 4, 2026", "2026-03-04", False), ("04/03/2026", "2026-03-04", True),
                                        ("25/03/2026", "2026-03-25", False), ("03/25/2026", "2026-03-25", False), ("31.02.2026", None, False), ("n/a", None, False)])
def test_dates(s, want, amb):
    assert parse_date(s) == (want, amb)


def test_currency_and_keys():
    assert find_currency("Total € 5")[:2] == ("EUR", True)
    assert find_currency("Total $5")[:2] == ("USD", False)
    assert find_currency("USD 5 / EUR 4")[0] is None        # conflicting codes: no guess
    assert find_currency("Total 5")[0] is None
    assert invoice_key("INV-O01/2026") == invoice_key("inv 001 2026")
