"""Entry point for the Databricks job tasks (and local runs).

Databricks (python_wheel_task, entry point `pkprices-lakehouse`):
    pkprices-lakehouse bronze --storage-account <name>
    pkprices-lakehouse silver --storage-account <name>
    pkprices-lakehouse gold   --storage-account <name>
Local (Linux/macOS with Java; used by the tests):
    pkprices-lakehouse all --raw data/raw --lake /tmp/lake --local
"""
from __future__ import annotations

import argparse
import json

from pkprices.spark.common import Paths, azure_paths, get_spark


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="pkprices lakehouse: bronze -> silver -> gold")
    p.add_argument("step", choices=["bronze", "silver", "gold", "all"])
    p.add_argument("--storage-account", help="ADLS Gen2 account (containers raw + lake)")
    p.add_argument("--raw", help="local/other raw root instead of ADLS")
    p.add_argument("--lake", help="local/other lake root instead of ADLS")
    p.add_argument("--local", action="store_true", help="start a local Spark session with Delta")
    p.add_argument("--reprocess", action="store_true", help="bronze: re-parse every file")
    args = p.parse_args(argv)

    if args.storage_account:
        paths = azure_paths(args.storage_account)
    elif args.raw and args.lake:
        paths = Paths(raw=args.raw, lake=args.lake)
    else:
        p.error("give --storage-account, or both --raw and --lake")

    spark = get_spark(local=args.local)
    if args.storage_account:
        from pkprices.spark.storage import configure_storage_key

        configure_storage_key(spark, args.storage_account)
    from pkprices.spark.bronze import run_bronze
    from pkprices.spark.gold import run_gold
    from pkprices.spark.silver import run_silver

    steps = ["bronze", "silver", "gold"] if args.step == "all" else [args.step]
    result = {}
    for step in steps:
        if step == "bronze":
            result["bronze"] = run_bronze(spark, paths, reprocess=args.reprocess)
        elif step == "silver":
            result["silver"] = run_silver(spark, paths)
        else:
            result["gold"] = run_gold(spark, paths)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
