"""Parse every raw file and load it into DuckDB (+ Parquet copies).

Tables (schema `main` in data/prices.duckdb):
    fct_city_price    week x city x item, status in {ok, not_reported}
    quarantine        price rows that failed validation (+ reason)
    fct_fx_daily      date x currency buy/sell (status ok)
    quarantine_fx     FX rows that failed validation (+ reason)
    file_manifest     data/manifest.csv
    file_errors       files that could not be parsed at all (LayoutError etc.)
    week_completeness per week: cities, items, rows; flagged if not 17 x 51
    pipeline_runs     one row per run

Idempotent: before inserting a file's rows we delete everything previously loaded from
that source_file AND any rows with the same primary key (week_end, city_code, item_no)
or (rate_date, currency).
"""
from __future__ import annotations

import argparse
import sys
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

from pkprices import download as dl
from pkprices.parsers.pbs_spi_excel import N_CITIES, N_ITEMS, parse_appendix_a
from pkprices.parsers.sbp_fx_pdf import parse_fx_pdf

DB_PATH = dl.DATA_DIR / "prices.duckdb"
PARQUET_DIR = dl.DATA_DIR / "parquet"

DDL = """
CREATE TABLE IF NOT EXISTS fct_city_price (
    week_end DATE NOT NULL, city_code VARCHAR NOT NULL, city VARCHAR NOT NULL,
    item_no INTEGER NOT NULL, item VARCHAR NOT NULL, unit VARCHAR,
    price_min DOUBLE, price_avg DOUBLE, price_max DOUBLE,
    status VARCHAR NOT NULL, source_file VARCHAR NOT NULL, loaded_at TIMESTAMP NOT NULL,
    PRIMARY KEY (week_end, city_code, item_no)
);
CREATE TABLE IF NOT EXISTS quarantine (
    week_end DATE, city_code VARCHAR, city VARCHAR, item_no INTEGER, item VARCHAR, unit VARCHAR,
    price_min DOUBLE, price_avg DOUBLE, price_max DOUBLE,
    status VARCHAR, source_file VARCHAR, loaded_at TIMESTAMP, reason VARCHAR
);
CREATE TABLE IF NOT EXISTS fct_fx_daily (
    rate_date DATE NOT NULL, currency VARCHAR NOT NULL, buy DOUBLE, sell DOUBLE,
    status VARCHAR NOT NULL, source_file VARCHAR NOT NULL, loaded_at TIMESTAMP NOT NULL,
    PRIMARY KEY (rate_date, currency)
);
CREATE TABLE IF NOT EXISTS quarantine_fx (
    rate_date DATE, currency VARCHAR, buy DOUBLE, sell DOUBLE, status VARCHAR,
    source_file VARCHAR, loaded_at TIMESTAMP, reason VARCHAR
);
CREATE TABLE IF NOT EXISTS file_errors (
    run_id VARCHAR, source_file VARCHAR, error_type VARCHAR, message VARCHAR, logged_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS week_completeness (
    week_end DATE PRIMARY KEY, source_file VARCHAR, n_cities INTEGER, n_items INTEGER,
    n_rows INTEGER, n_not_reported INTEGER, n_quarantined INTEGER, is_complete BOOLEAN,
    missing VARCHAR
);
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id VARCHAR PRIMARY KEY, started_at TIMESTAMP, finished_at TIMESTAMP,
    files_seen INTEGER, files_parsed INTEGER, files_failed INTEGER,
    rows_loaded INTEGER, rows_quarantined INTEGER
);
"""

PRICE_COLS = ["week_end", "city_code", "city", "item_no", "item", "unit",
              "price_min", "price_avg", "price_max", "status", "source_file", "loaded_at"]
FX_COLS = ["rate_date", "currency", "buy", "sell", "status", "source_file", "loaded_at"]


def connect(db_path: Path | str = DB_PATH) -> duckdb.DuckDBPyConnection:
    if str(db_path) != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute(DDL)
    return con


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def load_city_prices(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> tuple[int, int]:
    """Replace all rows from df's source file(s). Returns (rows_loaded, rows_quarantined)."""
    good = df[~df["status"].str.startswith("quarantine")][PRICE_COLS]
    bad = df[df["status"].str.startswith("quarantine")].copy()
    bad["reason"] = bad["status"].str.removeprefix("quarantine:")
    con.begin()
    try:
        for src in df["source_file"].unique():
            con.execute("DELETE FROM fct_city_price WHERE source_file = ?", [src])
            con.execute("DELETE FROM quarantine WHERE source_file = ?", [src])
        con.register("incoming", df[PRICE_COLS])
        # same key from a different (re-issued) file: the newest load wins
        con.execute("""DELETE FROM fct_city_price USING incoming i
                       WHERE fct_city_price.week_end = i.week_end
                         AND fct_city_price.city_code = i.city_code
                         AND fct_city_price.item_no = i.item_no""")
        con.unregister("incoming")
        con.register("good", good)
        con.execute(f"INSERT INTO fct_city_price SELECT {', '.join(PRICE_COLS)} FROM good")
        con.unregister("good")
        con.register("bad", bad[PRICE_COLS + ["reason"]])
        con.execute("INSERT INTO quarantine SELECT * FROM bad")
        con.unregister("bad")
        con.commit()
    except Exception:
        con.rollback()
        raise
    return len(good), len(bad)


def record_completeness(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> bool:
    """Flag (don't fail) a week that doesn't have 17 cities x 51 items."""
    wk = df["week_end"].iloc[0]
    n_c, n_i = df["city_code"].nunique(), df["item_no"].nunique()
    expected = N_CITIES * N_ITEMS
    missing = []
    if n_c != N_CITIES:
        missing.append(f"cities {n_c}/{N_CITIES}")
    if n_i != N_ITEMS:
        missing.append(f"items {n_i}/{N_ITEMS}")
    if len(df) != expected:
        missing.append(f"rows {len(df)}/{expected}")
    complete = not missing
    con.execute("DELETE FROM week_completeness WHERE week_end = ?", [wk])
    con.execute(
        "INSERT INTO week_completeness VALUES (?,?,?,?,?,?,?,?,?)",
        [wk, df["source_file"].iloc[0], n_c, n_i, len(df),
         int((df["status"] == "not_reported").sum()),
         int(df["status"].str.startswith("quarantine").sum()), complete, "; ".join(missing) or None],
    )
    return complete


def load_fx(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> tuple[int, int]:
    good = df[df["status"] == "ok"][FX_COLS]
    bad = df[df["status"] != "ok"].copy()
    bad["reason"] = bad["status"].str.removeprefix("quarantine:")
    con.begin()
    try:
        for src in df["source_file"].unique():
            con.execute("DELETE FROM fct_fx_daily WHERE source_file = ?", [src])
            con.execute("DELETE FROM quarantine_fx WHERE source_file = ?", [src])
        con.register("incoming", df[FX_COLS])
        con.execute("""DELETE FROM fct_fx_daily USING incoming i
                       WHERE fct_fx_daily.rate_date = i.rate_date
                         AND fct_fx_daily.currency = i.currency""")
        con.unregister("incoming")
        con.register("good", good)
        con.execute(f"INSERT INTO fct_fx_daily SELECT {', '.join(FX_COLS)} FROM good")
        con.unregister("good")
        con.register("bad", bad[FX_COLS + ["reason"]])
        con.execute("INSERT INTO quarantine_fx SELECT * FROM bad")
        con.unregister("bad")
        con.commit()
    except Exception:
        con.rollback()
        raise
    return len(good), len(bad)


def load_manifest(con: duckdb.DuckDBPyConnection, manifest_path: Path = dl.MANIFEST) -> int:
    rows = dl.read_manifest(manifest_path)
    con.execute("""CREATE OR REPLACE TABLE file_manifest (url VARCHAR, local_path VARCHAR,
                   sha256 VARCHAR, size_bytes BIGINT, downloaded_at TIMESTAMPTZ, http_status INTEGER)""")
    if rows:
        con.register("m", pd.DataFrame(rows))
        con.execute("""INSERT INTO file_manifest SELECT url, local_path, sha256,
                       CAST(size_bytes AS BIGINT), CAST(downloaded_at AS TIMESTAMPTZ),
                       CAST(http_status AS INTEGER) FROM m""")
        con.unregister("m")
    return len(rows)


def export_parquet(con: duckdb.DuckDBPyConnection, out_dir: Path = PARQUET_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for (t,) in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='main' "
        "AND table_type='BASE TABLE'"
    ).fetchall():
        dest = (out_dir / f"{t}.parquet").as_posix()
        con.execute(f"COPY {t} TO '{dest}' (FORMAT PARQUET)")


def run(db_path: Path | str = DB_PATH, pbs_dir: Path = dl.PBS_DIR, fx_dir: Path = dl.SBP_DIR,
        parquet: bool = True, verbose: bool = True) -> dict:
    con = connect(db_path)
    run_id = uuid.uuid4().hex[:12]
    started = _now()
    stats = dict(files_seen=0, files_parsed=0, files_failed=0, rows_loaded=0, rows_quarantined=0)
    incomplete = []

    jobs = [(p, "pbs") for p in sorted(Path(pbs_dir).glob("Annex_*.xlsx"))]
    jobs += [(p, "fx") for p in sorted(Path(fx_dir).glob("*.pdf"))]
    for path, kind in jobs:
        stats["files_seen"] += 1
        try:
            if kind == "pbs":
                df = parse_appendix_a(path)
                good, bad = load_city_prices(con, df)
                if not record_completeness(con, df):
                    incomplete.append(path.name)
            else:
                good, bad = load_fx(con, parse_fx_pdf(path))
            stats["files_parsed"] += 1
            stats["rows_loaded"] += good
            stats["rows_quarantined"] += bad
        except Exception as e:  # one bad file must not stop the run
            stats["files_failed"] += 1
            con.execute("INSERT INTO file_errors VALUES (?,?,?,?,?)",
                        [run_id, path.name, type(e).__name__, str(e), _now()])
            if verbose:
                print(f"FAILED {path.name}: {type(e).__name__}: {e}", file=sys.stderr)
                if not isinstance(e, ValueError):
                    traceback.print_exc()

    load_manifest(con)
    con.execute("INSERT INTO pipeline_runs VALUES (?,?,?,?,?,?,?,?)",
                [run_id, started, _now(), stats["files_seen"], stats["files_parsed"],
                 stats["files_failed"], stats["rows_loaded"], stats["rows_quarantined"]])
    if parquet:
        export_parquet(con)
    if verbose:
        print_summary(con, stats, incomplete)
    con.close()
    return {**stats, "run_id": run_id, "incomplete_weeks": incomplete}


def print_summary(con, stats: dict, incomplete: list[str]) -> None:
    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731
    n_weeks, first, last = q("SELECT count(DISTINCT week_end), min(week_end), max(week_end) FROM fct_city_price")[0]
    print("\n=== load summary ===")
    print(f"files seen/parsed/failed : {stats['files_seen']}/{stats['files_parsed']}/{stats['files_failed']}")
    print(f"rows loaded / quarantined: {stats['rows_loaded']} / {stats['rows_quarantined']}")
    print(f"price weeks              : {n_weeks}  ({first} .. {last})")
    rpw = q("SELECT count(*) c FROM fct_city_price GROUP BY week_end")
    if rpw:
        counts = sorted({r[0] for r in rpw})
        print(f"rows per week            : {counts}")
    print(f"status counts            : {dict(q('SELECT status, count(*) FROM fct_city_price GROUP BY 1 ORDER BY 1'))}")
    print(f"quarantined (prices)     : {dict(q('SELECT reason, count(*) FROM quarantine GROUP BY 1'))}")
    fx = q("SELECT count(DISTINCT rate_date), min(rate_date), max(rate_date) FROM fct_fx_daily")[0]
    print(f"fx days                  : {fx[0]}  ({fx[1]} .. {fx[2]})")
    print(f"incomplete weeks         : {incomplete or 'none'}")
    errs = q("SELECT source_file, message FROM file_errors WHERE run_id = (SELECT run_id FROM pipeline_runs ORDER BY started_at DESC LIMIT 1)")
    print(f"failed files             : {errs or 'none'}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Parse raw files and load DuckDB")
    p.add_argument("--db", default=str(DB_PATH))
    p.add_argument("--no-parquet", action="store_true")
    args = p.parse_args(argv)
    run(args.db, parquet=not args.no_parquet)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
