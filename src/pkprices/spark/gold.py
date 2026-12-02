"""Gold: analytics tables (same logic as the dbt marts) + data-quality checks.

- dim_city:  17 cities with province and coordinates (seed packaged with the wheel)
- dim_item:  51 items, latest published name/unit
- mart_weekly_prices_fx: national average per item per week (mean of city averages, not_reported
  excluded), USD sell rate of that day or the closest earlier working day (<= 7 days), and the
  week-over-week % change.

If any check fails the job raises, so a bad week never silently reaches Gold consumers.
"""
from __future__ import annotations

from importlib.resources import files

import pandas as pd
from pyspark.sql import SparkSession

from pkprices.spark.common import Paths, overwrite, read_delta

MART_SQL = """
WITH nat AS (
    SELECT week_end, item_no, avg(price_avg) AS national_avg_price, count(price_avg) AS cities_reporting
    FROM city_price WHERE status = 'ok'
    GROUP BY week_end, item_no
),
usd AS (SELECT rate_date, sell AS usd_sell_pkr FROM fx_daily WHERE currency = 'USD'),
nat_fx AS (
    SELECT n.*, u.rate_date AS fx_rate_date, u.usd_sell_pkr,
           row_number() OVER (PARTITION BY n.week_end, n.item_no ORDER BY u.rate_date DESC NULLS LAST) AS rn
    FROM nat n
    LEFT JOIN usd u ON u.rate_date <= n.week_end AND u.rate_date >= date_sub(n.week_end, 7)
)
SELECT f.week_end, f.item_no, i.item, i.unit,
       round(f.national_avg_price, 2) AS national_avg_price,
       f.cities_reporting, f.fx_rate_date, f.usd_sell_pkr,
       round(f.national_avg_price / f.usd_sell_pkr, 4) AS national_avg_price_usd,
       round(100.0 * (f.national_avg_price
             / lag(f.national_avg_price) OVER (PARTITION BY f.item_no ORDER BY f.week_end) - 1), 2)
           AS wow_pct_change
FROM nat_fx f JOIN dim_item i ON i.item_no = f.item_no
WHERE f.rn = 1
"""

DIM_ITEM_SQL = """
SELECT item_no, item, unit FROM (
    SELECT item_no, item, unit,
           row_number() OVER (PARTITION BY item_no ORDER BY week_end DESC) AS rn
    FROM city_price) WHERE rn = 1
"""

# (name, SQL returning the number of violating rows)
CHECKS = [
    ("unique (week_end, city_code, item_no)",
     "SELECT count(*) FROM (SELECT week_end, city_code, item_no FROM city_price "
     "GROUP BY 1, 2, 3 HAVING count(*) > 1)"),
    ("ok rows satisfy min <= avg <= max",
     "SELECT count(*) FROM city_price WHERE status = 'ok' "
     "AND NOT (price_min <= price_avg AND price_avg <= price_max)"),
    ("not_reported rows have NULL prices",
     "SELECT count(*) FROM city_price WHERE status = 'not_reported' "
     "AND (price_min IS NOT NULL OR price_avg IS NOT NULL OR price_max IS NOT NULL)"),
    ("no price is 0", "SELECT count(*) FROM city_price WHERE price_min = 0 OR price_avg = 0 OR price_max = 0"),
    ("status in (ok, not_reported)",
     "SELECT count(*) FROM city_price WHERE status NOT IN ('ok', 'not_reported')"),
    ("every city is in dim_city",
     "SELECT count(*) FROM (SELECT DISTINCT city_code FROM city_price) c "
     "LEFT ANTI JOIN dim_city d ON c.city_code = d.city_code"),
    ("every price week has a USD rate", "SELECT count(*) FROM mart WHERE usd_sell_pkr IS NULL"),
    ("FX sell >= buy > 0", "SELECT count(*) FROM fx_daily WHERE NOT (buy > 0 AND sell >= buy)"),
]


class DataQualityError(RuntimeError):
    pass


def city_seed(spark: SparkSession):
    text = files("pkprices.spark").joinpath("city_province.csv").read_text(encoding="utf-8")
    from io import StringIO

    pdf = pd.read_csv(StringIO(text), dtype={"city_code": str})
    pdf["city_code"] = pdf["city_code"].str.zfill(2)
    return spark.createDataFrame(pdf)


def run_gold(spark: SparkSession, paths: Paths) -> dict:
    read_delta(spark, paths.table("silver", "city_price")).createOrReplaceTempView("city_price")
    read_delta(spark, paths.table("silver", "fx_daily")).createOrReplaceTempView("fx_daily")

    seen = spark.sql("SELECT city_code, max(city) AS city FROM city_price GROUP BY city_code")
    dim_city = seen.join(city_seed(spark).drop("city"), "city_code", "left")
    dim_city.createOrReplaceTempView("dim_city")
    dim_item = spark.sql(DIM_ITEM_SQL)
    dim_item.createOrReplaceTempView("dim_item")
    mart = spark.sql(MART_SQL)
    mart.createOrReplaceTempView("mart")

    failures = {name: n for name, sql in CHECKS if (n := spark.sql(sql).collect()[0][0])}
    if failures:
        raise DataQualityError(f"Gold data-quality checks failed: {failures}")

    overwrite(dim_city, paths.table("gold", "dim_city"))
    overwrite(dim_item, paths.table("gold", "dim_item"))
    overwrite(mart, paths.table("gold", "mart_weekly_prices_fx"))
    return {"dim_city": dim_city.count(), "dim_item": dim_item.count(),
            "mart_rows": read_delta(spark, paths.table("gold", "mart_weekly_prices_fx")).count(),
            "checks_passed": len(CHECKS)}
