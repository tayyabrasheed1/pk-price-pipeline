from datetime import date
from pathlib import Path

import pytest

from pkprices.parsers.sbp_fx_pdf import CURRENCIES, parse_fx_pdf, parse_title_date, to_iso

FIXTURE = Path(__file__).parent / "fixtures" / "weighted-average-customer-exchange-rates-12-November-2026.pdf"


@pytest.fixture(scope="module")
def df():
    return parse_fx_pdf(FIXTURE)


def test_ten_currencies(df):
    assert len(df) == 10
    assert sorted(df["currency"]) == CURRENCIES
    assert (df["status"] == "ok").all()


def test_date(df):
    assert set(df["rate_date"]) == {date(2026, 11, 12)}


def test_values(df):
    usd = df.set_index("currency").loc["USD"]
    assert 200 < usd["buy"] < 400 and 200 < usd["sell"] < 400
    assert (usd["buy"], usd["sell"]) == (276.2975, 276.7544)  # read from the PDF
    assert (df["sell"] >= df["buy"]).all()
    assert (df[["buy", "sell"]] > 0).all().all()


@pytest.mark.parametrize("text,expected", [
    ("Rates1 as on 12-Nov-26", date(2026, 11, 12)),
    ("as on 01-December-2026", date(2026, 12, 1)),
    ("as on 4/2/26", date(2026, 2, 4)),
])
def test_title_dates(text, expected):
    assert parse_title_date(text) == expected


def test_name_mapping():
    assert to_iso("U.S. Dollar") == "USD"
    assert to_iso("Pound Sterling") == "GBP"
    assert to_iso("usd") == "USD"
    assert to_iso("CURRENCY") is None
