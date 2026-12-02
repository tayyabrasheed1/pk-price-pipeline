"""Polite, cached downloader for PBS and SBP source files.

Rules:
- one request at a time, 1.5 s sleep between network requests
- descriptive User-Agent
- never re-download a file that already exists in data/raw/
- raw files are never modified after download
- every new download is recorded in data/manifest.csv
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx

USER_AGENT = "pk-price-pipeline (student portfolio project)"
TIMEOUT_S = 60
RETRIES = 2
SLEEP_S = 1.5

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PBS_DIR = RAW_DIR / "pbs_spi"
SBP_DIR = RAW_DIR / "sbp_fx"
MANIFEST = DATA_DIR / "manifest.csv"

MANIFEST_FIELDS = ["url", "local_path", "sha256", "size_bytes", "downloaded_at", "http_status"]

MAGIC = {
    ".xlsx": b"PK\x03\x04",  # xlsx is a zip container
    ".pdf": b"%PDF",
}

_last_request_at = 0.0


class DownloadError(RuntimeError):
    """The server did not return the file we expected (blocked, 404, HTML page...)."""


def _polite_wait() -> None:
    global _last_request_at
    wait = SLEEP_S - (time.monotonic() - _last_request_at)
    if wait > 0:
        time.sleep(wait)
    _last_request_at = time.monotonic()


def client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT_S,
        follow_redirects=True,
    )


def get(url: str, http: httpx.Client | None = None) -> httpx.Response:
    """GET with polite delay and 2 retries (exponential backoff) on network/5xx errors."""
    own = http is None
    http = http or client()
    try:
        for attempt in range(RETRIES + 1):
            _polite_wait()
            try:
                resp = http.get(url)
                if resp.status_code < 500:
                    return resp
            except httpx.TransportError:
                if attempt == RETRIES:
                    raise
            time.sleep(2 ** (attempt + 1))
        return resp
    finally:
        if own:
            http.close()


def filename_from_url(url: str) -> str:
    return unquote(Path(urlparse(url).path).name)


def check_magic(content: bytes, suffix: str) -> bool:
    magic = MAGIC.get(suffix.lower())
    return magic is None or content.startswith(magic)


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def append_manifest(row: dict, manifest_path: Path = MANIFEST) -> None:
    """Append one row to the manifest CSV, writing the header if the file is new."""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    new = not manifest_path.exists() or manifest_path.stat().st_size == 0
    with manifest_path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: row[k] for k in MANIFEST_FIELDS})


def read_manifest(manifest_path: Path = MANIFEST) -> list[dict]:
    if not manifest_path.exists():
        return []
    with manifest_path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fetch(
    url: str,
    dest_dir: Path,
    http: httpx.Client | None = None,
    manifest_path: Path = MANIFEST,
) -> Path:
    """Download `url` into `dest_dir` unless already cached. Returns the local path.

    Raises DownloadError if the response is not a real file of the expected type.
    """
    dest_dir = Path(dest_dir)
    dest = dest_dir / filename_from_url(url)
    if dest.exists() and dest.stat().st_size > 0:
        return dest  # cache hit: never re-download

    resp = get(url, http)
    ctype = resp.headers.get("content-type", "")
    if resp.status_code != 200:
        raise DownloadError(f"{url}: HTTP {resp.status_code}")
    if not check_magic(resp.content, dest.suffix):
        raise DownloadError(
            f"{url}: expected a {dest.suffix} file but got content-type {ctype!r} "
            f"starting with {resp.content[:15]!r} (probably an HTML error page)"
        )

    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(resp.content)
    tmp.replace(dest)
    try:
        local = dest.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        local = dest.as_posix()
    append_manifest(
        {
            "url": url,
            "local_path": local,
            "sha256": sha256_bytes(resp.content),
            "size_bytes": len(resp.content),
            "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "http_status": resp.status_code,
        },
        manifest_path,
    )
    return dest


TEST_URLS = [
    ("https://www.pbs.gov.pk/wp-content/uploads/2020/07/Annex_12.11.2026.xlsx", PBS_DIR),
    ("https://www.pbs.gov.pk/wp-content/uploads/2020/07/3.-SPI-Report-12.11.2026.xlsx", PBS_DIR),
    (
        "https://www.sbp.org.pk/assets/document/"
        "weighted-average-customer-exchange-rates-12-November-2026.pdf",
        SBP_DIR,
    ),
]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Download PBS/SBP source files")
    p.add_argument("--test", action="store_true", help="download the 3 sample files")
    p.add_argument("urls", nargs="*", help="explicit URLs (saved under data/raw/misc)")
    args = p.parse_args(argv)

    jobs = list(TEST_URLS) if args.test else [(u, RAW_DIR / "misc") for u in args.urls]
    if not jobs:
        p.print_help()
        return 1
    failed = 0
    with client() as http:
        for url, dest_dir in jobs:
            try:
                path = fetch(url, dest_dir, http)
                print(f"OK    {path.stat().st_size:>9,} B  {path.relative_to(PROJECT_ROOT)}")
            except (DownloadError, httpx.HTTPError) as e:
                failed += 1
                print(f"FAIL  {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
