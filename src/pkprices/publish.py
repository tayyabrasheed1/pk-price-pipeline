"""Export the tables the dashboard reads to small Parquet files in data/published/.

These files are committed to the repo so the dashboard can run anywhere (e.g. Streamlit
Community Cloud) without the raw downloads or the DuckDB file. File names are
<schema>__<table>.parquet so the dashboard can rebuild the same schemas in memory.
"""
from __future__ import annotations

import duckdb

from pkprices import download as dl
from pkprices.load import DB_PATH

PUBLISHED_DIR = dl.DATA_DIR / "published"

TABLES = [
    ("analytics", "dim_city"),
    ("analytics", "dim_item"),
    ("analytics", "fct_city_price"),
    ("analytics", "mart_weekly_prices_fx"),
    ("analytics", "mart_pipeline_health"),
    ("main", "quarantine"),
    ("main", "quarantine_fx"),
    ("main", "week_completeness"),
    ("main", "file_errors"),
]


def publish(db_path=DB_PATH, out_dir=PUBLISHED_DIR) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    with duckdb.connect(str(db_path), read_only=True) as con:
        for schema, table in TABLES:
            dest = out_dir / f"{schema}__{table}.parquet"
            con.execute(f"COPY {schema}.{table} TO '{dest.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
            written.append(dest.name)
    return written


def main() -> int:
    files = publish()
    total = sum((PUBLISHED_DIR / f).stat().st_size for f in files)
    print(f"published {len(files)} tables to {PUBLISHED_DIR} ({total / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
