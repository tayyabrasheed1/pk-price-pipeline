"""Run the whole pipeline: discover + download -> parse/load -> dbt build -> publish.

    python scripts/run_all.py            # full run (polite downloads, cached)
    python scripts/run_all.py --offline  # skip downloads, use what is in data/raw/
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def step(name: str, cmd: list[str], cwd: Path = ROOT) -> None:
    print(f"\n=== {name} ===\n$ {' '.join(cmd)}", flush=True)
    r = subprocess.run(cmd, cwd=cwd)
    if r.returncode != 0:
        sys.exit(f"step '{name}' failed with exit code {r.returncode}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--offline", action="store_true", help="skip discovery/downloads")
    args = p.parse_args()
    py = sys.executable
    if not args.offline:
        step("discover + download", [py, "-m", "pkprices.discover", "--download"])
    step("parse + load", [py, "-m", "pkprices.load"])
    dbt = shutil.which("dbt", path=str(Path(py).parent)) or "dbt"
    # seeds are tiny; a full refresh keeps them correct when their columns change
    step("dbt seed", [dbt, "seed", "--full-refresh", "--profiles-dir", "."], cwd=ROOT / "dbt_project")
    step("dbt build", [dbt, "build", "--profiles-dir", "."], cwd=ROOT / "dbt_project")
    step("publish dashboard snapshot", [py, "-m", "pkprices.publish"])
    print("\nDone. Open the dashboard with:  streamlit run app/dashboard.py")


if __name__ == "__main__":
    main()
