import duckdb

from pkprices import publish


def test_publish_writes_one_parquet_per_table(tmp_path):
    db = tmp_path / "t.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE SCHEMA analytics")
        for schema, table in publish.TABLES:
            con.execute(f"CREATE TABLE {schema}.{table} AS SELECT 1 AS x")
    out = tmp_path / "pub"
    files = publish.publish(db, out)
    assert sorted(files) == sorted(f"{s}__{t}.parquet" for s, t in publish.TABLES)
    with duckdb.connect() as con:
        assert con.execute(f"SELECT x FROM '{(out / files[0]).as_posix()}'").fetchall() == [(1,)]


def test_city_seed_copies_are_identical():
    """dbt seed and the copy packaged for the Spark jobs must not drift apart."""
    from pathlib import Path
    root = Path(__file__).parents[1]
    a = (root / "dbt_project/seeds/city_province.csv").read_text(encoding="utf-8").strip().splitlines()
    b = (root / "src/pkprices/spark/city_province.csv").read_text(encoding="utf-8").strip().splitlines()
    assert a == b
