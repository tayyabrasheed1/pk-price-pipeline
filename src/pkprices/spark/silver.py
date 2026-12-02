"""Silver: validated, de-duplicated tables with one row per business key.

- city_price: (week_end, city_code, item_no), status ok / not_reported, MERGEd (idempotent)
- fx_daily:   (rate_date, currency), status ok, MERGEd
- quarantine / quarantine_fx: rows that failed validation, with the reason
- week_completeness: does each week have all 17 cities x 51 items?
"""
from __future__ import annotations

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from pkprices.spark.common import Paths, is_delta, merge_upsert, overwrite, read_delta

N_CITIES, N_ITEMS = 17, 51
PRICE_KEY = ["week_end", "city_code", "item_no"]
FX_KEY = ["rate_date", "currency"]


def latest_per_key(df: DataFrame, keys: list[str]) -> DataFrame:
    """If a week is re-issued in another file, the most recently loaded row wins."""
    w = Window.partitionBy(*keys).orderBy(F.col("loaded_at").desc(), F.col("source_file").desc())
    return df.withColumn("_rn", F.row_number().over(w)).filter("_rn = 1").drop("_rn")


def split_valid(df: DataFrame, valid: list[str]) -> tuple[DataFrame, DataFrame]:
    good = df.filter(F.col("status").isin(valid))
    bad = (df.filter(F.col("status").startswith("quarantine"))
           .withColumn("reason", F.regexp_replace("status", "^quarantine:", "")))
    return good, bad


def completeness(prices: DataFrame) -> DataFrame:
    return (prices.groupBy("week_end")
            .agg(F.countDistinct("city_code").alias("n_cities"),
                 F.countDistinct("item_no").alias("n_items"),
                 F.count("*").alias("n_rows"),
                 F.sum(F.when(F.col("status") == "not_reported", 1).otherwise(0)).alias("n_not_reported"))
            .withColumn("is_complete", (F.col("n_cities") == N_CITIES) & (F.col("n_items") == N_ITEMS)
                        & (F.col("n_rows") == N_CITIES * N_ITEMS)))


def run_silver(spark: SparkSession, paths: Paths) -> dict:
    summary = {}
    price_src = paths.table("bronze", "city_price")
    if is_delta(spark, price_src):
        good, bad = split_valid(read_delta(spark, price_src), ["ok", "not_reported"])
        merge_upsert(spark, latest_per_key(good, PRICE_KEY), paths.table("silver", "city_price"), PRICE_KEY)
        overwrite(bad, paths.table("silver", "quarantine"))
        silver_prices = read_delta(spark, paths.table("silver", "city_price"))
        overwrite(completeness(silver_prices), paths.table("silver", "week_completeness"))
        summary["city_price_rows"] = silver_prices.count()
        summary["quarantined_prices"] = bad.count()

    fx_src = paths.table("bronze", "fx_daily")
    if is_delta(spark, fx_src):
        good, bad = split_valid(read_delta(spark, fx_src), ["ok"])
        merge_upsert(spark, latest_per_key(good, FX_KEY), paths.table("silver", "fx_daily"), FX_KEY)
        overwrite(bad, paths.table("silver", "quarantine_fx"))
        summary["fx_rows"] = read_delta(spark, paths.table("silver", "fx_daily")).count()
        summary["quarantined_fx"] = bad.count()
    return summary
