import shutil
from pathlib import Path

import pytest

from pkprices import load
from pkprices.parsers.pbs_spi_excel import parse_appendix_a
from pkprices.parsers.sbp_fx_pdf import parse_fx_pdf

FIX = Path(__file__).parent / "fixtures"
ANNEX = FIX / "Annex_12.11.2026.xlsx"
FX = FIX / "weighted-average-customer-exchange-rates-12-November-2026.pdf"


@pytest.fixture()
def con():
    c = load.connect(":memory:")
    yield c
    c.close()


def test_loading_twice_is_idempotent(con):
    df = parse_appendix_a(ANNEX)
    load.load_city_prices(con, df)
    load.load_city_prices(con, df)
    assert con.execute("SELECT count(*) FROM fct_city_price").fetchone()[0] == 867
    fx = parse_fx_pdf(FX)
    load.load_fx(con, fx)
    load.load_fx(con, fx)
    assert con.execute("SELECT count(*) FROM fct_fx_daily").fetchone()[0] == 10


def test_quarantined_rows_go_to_quarantine(con):
    df = parse_appendix_a(ANNEX)
    df.loc[0, "status"] = "quarantine:min_avg_max"
    good, bad = load.load_city_prices(con, df)
    assert (good, bad) == (866, 1)
    assert con.execute("SELECT reason FROM quarantine").fetchall() == [("min_avg_max",)]
    load.load_city_prices(con, df)  # reload does not duplicate quarantine either
    assert con.execute("SELECT count(*) FROM quarantine").fetchone()[0] == 1


def test_run_continues_after_bad_file(tmp_path):
    pbs, fx = tmp_path / "pbs", tmp_path / "fx"
    pbs.mkdir(), fx.mkdir()
    shutil.copy(ANNEX, pbs)
    (pbs / "Annex_01.01.2020.xlsx").write_bytes(b"PK\x03\x04 not really a workbook")
    shutil.copy(FX, fx)
    stats = load.run(tmp_path / "t.duckdb", pbs, fx, parquet=False, verbose=False)
    assert stats["files_seen"] == 3
    assert stats["files_parsed"] == 2 and stats["files_failed"] == 1
    con = load.connect(tmp_path / "t.duckdb")
    assert con.execute("SELECT count(*) FROM fct_city_price").fetchone()[0] == 867
    assert con.execute("SELECT source_file FROM file_errors").fetchall() == [("Annex_01.01.2020.xlsx",)]
    assert con.execute("SELECT is_complete FROM week_completeness").fetchall() == [(True,)]
    con.close()
