"""Shared helpers for the lakehouse jobs: paths, Spark session, Delta utilities."""
from __future__ import annotations

from dataclasses import dataclass

from pyspark.sql import DataFrame, SparkSession


@dataclass(frozen=True)
class Paths:
    """raw: folder holding pbs_spi/ and sbp_fx/ (the downloaded originals).
    lake: folder holding bronze/, silver/ and gold/ Delta tables."""

    raw: str
    lake: str

    def table(self, layer: str, name: str) -> str:
        return f"{self.lake.rstrip('/')}/{layer}/{name}"


def azure_paths(storage_account: str) -> Paths:
    """ADLS Gen2 layout: container `raw` for originals, container `lake` for Delta tables."""
    return Paths(
        raw=f"abfss://raw@{storage_account}.dfs.core.windows.net",
        lake=f"abfss://lake@{storage_account}.dfs.core.windows.net",
    )


def get_spark(local: bool = False) -> SparkSession:
    if not local:
        return SparkSession.builder.getOrCreate()  # Databricks: session already configured
    from delta import configure_spark_with_delta_pip

    builder = (
        SparkSession.builder.master("local[2]")
        .appName("pkprices-lakehouse")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.session.timeZone", "UTC")
    )
    return configure_spark_with_delta_pip(builder).getOrCreate()


def is_delta(spark: SparkSession, path: str) -> bool:
    from delta.tables import DeltaTable

    try:
        return DeltaTable.isDeltaTable(spark, path)
    except Exception:  # path does not exist yet
        return False


def read_delta(spark: SparkSession, path: str) -> DataFrame:
    return spark.read.format("delta").load(path)


def overwrite(df: DataFrame, path: str) -> None:
    df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save(path)


def merge_upsert(spark: SparkSession, df: DataFrame, path: str, keys: list[str]) -> None:
    """Idempotent upsert: update rows whose key exists, insert the rest."""
    from delta.tables import DeltaTable

    if not is_delta(spark, path):
        df.write.format("delta").mode("overwrite").save(path)
        return
    cond = " AND ".join(f"t.{k} = s.{k}" for k in keys)
    (DeltaTable.forPath(spark, path).alias("t")
     .merge(df.alias("s"), cond)
     .whenMatchedUpdateAll()
     .whenNotMatchedInsertAll()
     .execute())


def replace_files(spark: SparkSession, df: DataFrame, path: str, source_files: list[str]) -> None:
    """Delete every row that came from these source files, then append the new rows.
    Re-processing a file therefore never duplicates it."""
    from delta.tables import DeltaTable

    if not is_delta(spark, path):
        df.write.format("delta").mode("overwrite").save(path)
        return
    if source_files:
        quoted = ", ".join("'" + f.replace("'", "''") + "'" for f in source_files)
        DeltaTable.forPath(spark, path).delete(f"source_file IN ({quoted})")
    df.write.format("delta").mode("append").save(path)
