"""End-to-end tests of the Spark/Delta lakehouse jobs on local Spark.

Skipped automatically where PySpark or a working local Spark is not available
(e.g. Windows without winutils); they run in CI on Linux (see .github/workflows/tests.yml).
"""
import shutil
from pathlib import Path

import pytest

pytest.importorskip("pyspark")
pytest.importorskip("delta")

FIX = Path(__file__).parent / "fixtures"
ANNEX = FIX / "Annex_12.11.2026.xlsx"
FX = FIX / "weighted-average-customer-exchange-rates-12-November-2026.pdf"


@pytest.fixture(scope="module")
def spark():
    from pkprices.spark.common import get_spark

    try:
        s = get_spark(local=True)
    except Exception as e:  # pragma: no cover - environment specific
        pytest.skip(f"local Spark unavailable: {e}")
    yield s
    s.stop()


@pytest.fixture()
def paths(tmp_path):
    from pkprices.spark.common import Paths

    raw = tmp_path / "raw"
    (raw / "pbs_spi").mkdir(parents=True)
    (raw / "sbp_fx").mkdir(parents=True)
    shutil.copy(ANNEX, raw / "pbs_spi")
    shutil.copy(FX, raw / "sbp_fx")
    return Paths(raw=raw.as_posix(), lake=(tmp_path / "lake").as_posix())


def _count(spark, paths, layer, table):
    return spark.read.format("delta").load(paths.table(layer, table)).count()


def test_bronze_silver_gold_end_to_end(spark, paths):
    from pkprices.spark.bronze import run_bronze
    from pkprices.spark.gold import run_gold
    from pkprices.spark.silver import run_silver

    b = run_bronze(spark, paths)
    assert b["pbs"]["parsed"] == 1 and b["pbs"]["rows"] == 867
    assert b["fx"]["parsed"] == 1 and b["fx"]["rows"] == 10
    assert b["failed_files"] == []

    s = run_silver(spark, paths)
    assert s["city_price_rows"] == 867 and s["quarantined_prices"] == 0
    assert s["fx_rows"] == 10

    g = run_gold(spark, paths)
    assert g == {"dim_city": 17, "dim_item": 51, "mart_rows": 51, "checks_passed": g["checks_passed"]}

    mart = spark.read.format("delta").load(paths.table("gold", "mart_weekly_prices_fx"))
    tomatoes = mart.filter("item = 'Tomatoes'").collect()[0]
    assert tomatoes.usd_sell_pkr == 276.7544
    assert tomatoes.cities_reporting == 17

    comp = spark.read.format("delta").load(paths.table("silver", "week_completeness")).collect()
    assert [(r.n_cities, r.n_items, r.is_complete) for r in comp] == [(17, 51, True)]


def test_rerun_is_idempotent_and_skips_parsed_files(spark, paths):
    from pkprices.spark.bronze import run_bronze
    from pkprices.spark.silver import run_silver

    run_bronze(spark, paths)
    run_silver(spark, paths)
    again = run_bronze(spark, paths)
    assert again["pbs"]["new"] == 0 and again["fx"]["new"] == 0  # nothing re-parsed
    run_bronze(spark, paths, reprocess=True)  # forced re-parse must not duplicate
    run_silver(spark, paths)
    assert _count(spark, paths, "bronze", "city_price") == 867
    assert _count(spark, paths, "silver", "city_price") == 867
    assert _count(spark, paths, "bronze", "file_log") == 2


def test_bad_file_is_logged_and_run_continues(spark, paths):
    from pkprices.spark.bronze import run_bronze

    Path(paths.raw, "pbs_spi", "Annex_01.01.2020.xlsx").write_bytes(b"PK\x03\x04 not a workbook")
    b = run_bronze(spark, paths)
    assert b["failed_files"] == ["Annex_01.01.2020.xlsx"]
    assert b["pbs"]["parsed"] == 1
    log = spark.read.format("delta").load(paths.table("bronze", "file_log"))
    assert log.filter("status = 'failed'").count() == 1


def test_quality_check_fails_loudly(spark, paths):
    from pyspark.sql import functions as F

    from pkprices.spark.bronze import run_bronze
    from pkprices.spark.gold import DataQualityError, run_gold
    from pkprices.spark.silver import run_silver

    run_bronze(spark, paths)
    run_silver(spark, paths)
    p = paths.table("silver", "city_price")
    df = spark.read.format("delta").load(p).withColumn(
        "price_min", F.when(F.col("item_no") == 1, F.lit(99999.0)).otherwise(F.col("price_min")))
    df = spark.createDataFrame(df.collect(), df.schema)  # materialise before overwriting the source
    df.write.format("delta").mode("overwrite").save(p)
    with pytest.raises(DataQualityError, match="min <= avg <= max"):
        run_gold(spark, paths)
