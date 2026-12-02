from datetime import date
from pathlib import Path

import openpyxl
import pytest

from pkprices.parsers.pbs_spi_excel import LayoutError, parse_appendix_a

FIXTURE = Path(__file__).parent / "fixtures" / "Annex_12.11.2026.xlsx"


@pytest.fixture(scope="module")
def df():
    return parse_appendix_a(FIXTURE)


def test_shape(df):
    assert len(df) == 867
    assert df["city_code"].nunique() == 17
    assert df["item_no"].nunique() == 51
    assert not df.duplicated(["week_end", "city_code", "item_no"]).any()


def test_city_codes(df):
    assert sorted(df["city_code"].unique()) == [f"{i:02d}" for i in range(1, 18)]


def test_week_end(df):
    assert set(df["week_end"]) == {date(2026, 11, 12)}


def test_not_reported(df):
    # The sheet has 39 zero cells in total, but 30 of them sit in
    # the "% change" / yearly-average columns. Only 3 MIN/AVG/MAX triples are 0/0/0
    # (Rice IRRI-6/9 in Gujranwala, Sialkot, Lahore).
    nr = df[df["status"] == "not_reported"]
    assert len(nr) == 3
    assert set(nr["city"]) == {"Gujranwala", "Sialkot", "Lahore"}
    assert set(nr["item_no"]) == {3}
    assert nr[["price_min", "price_avg", "price_max"]].isna().all().all()


def test_no_zero_prices_and_ordering(df):
    prices = df[["price_min", "price_avg", "price_max"]]
    assert not (prices == 0).any().any()
    ok = df[df["status"] == "ok"]
    assert (ok["price_min"] <= ok["price_avg"]).all()
    assert (ok["price_avg"] <= ok["price_max"]).all()


def test_spot_values(df):
    isb = df[(df.city == "Islamabad") & (df.item_no == 1)].iloc[0]
    assert isb["item"] == "Wheat Flour Bag" and isb["unit"] == "20 Kg"
    assert (isb.price_min, isb.price_avg, isb.price_max) == (3386.67, 3433.18, 3493.33)
    qta = df[(df.city == "Quetta") & (df.item_no == 23)].iloc[0]
    assert qta["item"] == "Tomatoes"
    assert (qta.price_min, qta.price_avg, qta.price_max) == (190, 204.78, 220)


def _mutated(tmp_path, fn):
    wb = openpyxl.load_workbook(FIXTURE)
    fn(wb["Appendix-A"])
    out = tmp_path / "mutated.xlsx"
    wb.save(out)
    return parse_appendix_a(out)


def test_quarantine_rules(tmp_path):
    def mutate(ws):
        ws["D7"] = "n/a"      # Islamabad item 1 MIN -> non-numeric
        ws["G7"] = 99999      # Rawalpindi item 1 MIN > AVG
    d = _mutated(tmp_path, mutate)
    s = d.set_index(["city", "item_no"])["status"]
    assert s[("Islamabad", 1)] == "quarantine:non_numeric"
    assert s[("Rawalpindi", 1)] == "quarantine:min_avg_max"


def test_layout_error_without_sl_rows(tmp_path):
    def mutate(ws):
        for row in ws.iter_rows():
            if isinstance(row[0].value, str) and row[0].value.startswith("SL."):
                row[0].value = "XX"
    with pytest.raises(LayoutError, match="SL."):
        _mutated(tmp_path, mutate)
