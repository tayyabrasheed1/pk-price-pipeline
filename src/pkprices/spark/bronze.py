"""Bronze: parse new raw files (Excel / PDF) into Delta tables, one row per parsed record.

Every record keeps its validation `status` (ok / not_reported / quarantine:<reason>); nothing is
dropped here. A file_log table records which files were parsed or failed, so only new or
previously failed files are processed on the next run.
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

import pandas as pd
from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import (DateType, DoubleType, IntegerType, LongType, StringType, StructField,
                               StructType, TimestampType)

from pkprices.parsers.pbs_spi_excel import parse_appendix_a
from pkprices.parsers.sbp_fx_pdf import parse_fx_pdf
from pkprices.spark.common import Paths, is_delta, read_delta, replace_files

CITY_PRICE_SCHEMA = StructType([
    StructField("week_end", DateType()), StructField("city_code", StringType()),
    StructField("city", StringType()), StructField("item_no", IntegerType()),
    StructField("item", StringType()), StructField("unit", StringType()),
    StructField("price_min", DoubleType()), StructField("price_avg", DoubleType()),
    StructField("price_max", DoubleType()), StructField("status", StringType()),
    StructField("source_file", StringType()), StructField("loaded_at", TimestampType()),
])
FX_SCHEMA = StructType([
    StructField("rate_date", DateType()), StructField("currency", StringType()),
    StructField("buy", DoubleType()), StructField("sell", DoubleType()),
    StructField("status", StringType()), StructField("source_file", StringType()),
    StructField("loaded_at", TimestampType()),
])
FILE_LOG_SCHEMA = StructType([
    StructField("source_file", StringType()), StructField("kind", StringType()),
    StructField("path", StringType()), StructField("size_bytes", LongType()),
    StructField("status", StringType()), StructField("error", StringType()),
    StructField("rows", LongType()), StructField("processed_at", TimestampType()),
])

SOURCES = {  # kind -> (raw sub-folder, file glob, parser, output table, schema)
    "pbs": ("pbs_spi", "Annex_*.xlsx", parse_appendix_a, "city_price", CITY_PRICE_SCHEMA),
    "fx": ("sbp_fx", "*.pdf", parse_fx_pdf, "fx_daily", FX_SCHEMA),
}


def _py(v):
    """One pandas/numpy value -> plain Python value Spark accepts; NaN/NaT -> None."""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if hasattr(v, "item"):  # numpy scalar
        return v.item()
    return v


def _rows(df: pd.DataFrame, schema: StructType) -> list[tuple]:
    """pandas -> plain Python tuples in schema order; NaN becomes NULL (Spark would keep NaN)."""
    cols = [f.name for f in schema.fields]
    return [tuple(_py(v) for v in r) for r in df[cols].itertuples(index=False, name=None)]


def _list_files(spark: SparkSession, folder: str, glob: str) -> pd.DataFrame:
    try:
        listing = (spark.read.format("binaryFile").option("pathGlobFilter", glob)
                   .load(folder).select("path", "length"))
        out = listing.toPandas()
    except Exception as e:  # folder missing / empty
        if "Path does not exist" in str(e) or "PATH_NOT_FOUND" in str(e):
            return pd.DataFrame(columns=["path", "length"])
        raise
    out["source_file"] = out["path"].map(lambda p: unquote(p.rsplit("/", 1)[-1]))
    return out


def run_bronze(spark: SparkSession, paths: Paths, reprocess: bool = False) -> dict:
    log_path = paths.table("bronze", "file_log")
    done: set[str] = set()
    if is_delta(spark, log_path) and not reprocess:
        done = {r.source_file for r in read_delta(spark, log_path)
                .filter(F.col("status") == "parsed").select("source_file").collect()}

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    summary = {}
    log_rows: list[tuple] = []
    for kind, (folder, glob, parser, table, schema) in SOURCES.items():
        files = _list_files(spark, f"{paths.raw.rstrip('/')}/{folder}", glob)
        new = files[~files["source_file"].isin(done)]
        parsed_rows: list[tuple] = []
        parsed_names: list[str] = []
        if len(new):
            contents = (spark.read.format("binaryFile").load(new["path"].tolist())
                        .select("path", "content").collect())
            with tempfile.TemporaryDirectory() as tmp:
                for rec in contents:
                    name = unquote(rec.path.rsplit("/", 1)[-1])
                    local = Path(tmp) / name
                    local.write_bytes(bytes(rec.content))
                    try:
                        rows = _rows(parser(local), schema)
                        parsed_rows += rows
                        parsed_names.append(name)
                        log_rows.append((name, kind, rec.path, len(rec.content), "parsed", None, len(rows), now))
                    except Exception as e:  # one bad file never stops the run
                        log_rows.append((name, kind, rec.path, len(rec.content), "failed",
                                         f"{type(e).__name__}: {e}"[:1000], 0, now))
        if parsed_names:
            replace_files(spark, spark.createDataFrame(parsed_rows, schema),
                          paths.table("bronze", table), parsed_names)
        summary[kind] = {"files_seen": len(files), "new": len(new), "parsed": len(parsed_names),
                         "rows": len(parsed_rows)}

    if log_rows:
        replace_files(spark, spark.createDataFrame(log_rows, FILE_LOG_SCHEMA), log_path,
                      [r[0] for r in log_rows])
    summary["failed_files"] = [r[0] for r in log_rows if r[4] == "failed"]
    return summary
