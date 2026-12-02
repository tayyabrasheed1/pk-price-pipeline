"""Upload raw files that are not yet in ADLS (container `raw`), keeping the local layout:
    data/raw/pbs_spi/Annex_*.xlsx  -> raw/pbs_spi/...
    data/raw/sbp_fx/*.pdf          -> raw/sbp_fx/...

Authentication uses DefaultAzureCredential: `az login` locally, OIDC (azure/login) in GitHub
Actions. No keys or secrets are stored anywhere.

    python -m pkprices.azure_upload --account <storage account>
"""
from __future__ import annotations

import argparse
from pathlib import Path

from pkprices import download as dl

PATTERNS = {"pbs_spi": "Annex_*.xlsx", "sbp_fx": "*.pdf"}


def files_to_upload(raw_dir: Path, existing: set[str]) -> list[tuple[Path, str]]:
    out = []
    for folder, pattern in PATTERNS.items():
        for p in sorted((raw_dir / folder).glob(pattern)):
            name = f"{folder}/{p.name}"
            if name not in existing:
                out.append((p, name))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Upload new raw files to ADLS")
    ap.add_argument("--account", required=True)
    ap.add_argument("--container", default="raw")
    ap.add_argument("--raw-dir", default=str(dl.RAW_DIR))
    args = ap.parse_args(argv)

    from azure.identity import DefaultAzureCredential
    from azure.storage.blob import ContainerClient

    client = ContainerClient(f"https://{args.account}.blob.core.windows.net", args.container,
                             credential=DefaultAzureCredential())
    existing = {b.name for b in client.list_blobs()}
    todo = files_to_upload(Path(args.raw_dir), existing)
    for path, name in todo:
        with path.open("rb") as f:
            client.upload_blob(name, f, overwrite=False)
        print(f"uploaded {name} ({path.stat().st_size:,} B)")
    print(f"{len(todo)} new file(s) uploaded; {len(existing)} already in {args.container}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
