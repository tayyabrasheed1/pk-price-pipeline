"""Discover which source files exist.

PBS: https://www.pbs.gov.pk/price-statistics/ renders its archive with the wpDataTables
plugin; the file links are embedded in the page HTML, so we scrape them from there.
Fallback: probe Annex_DD.MM.YYYY.xlsx for every Thursday going backwards, stopping
after 8 consecutive misses.

SBP: the "Weighted Average Customer Exchange Rates" archive page loads a public JSON
index (get-economic-data-by-cat-external) listing every daily PDF with its date.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime, timedelta

from urllib.parse import urljoin

import httpx

from pkprices import download as dl

PBS_PAGE = "https://www.pbs.gov.pk/price-statistics/"
PBS_BASE = "https://www.pbs.gov.pk/"
PBS_UPLOADS = PBS_BASE + "wp-content/uploads/2020/07/"
# the archive is a JS array of {date: "DD-MM-YYYY", annexure: "...", annexureExcel: "..."}
JS_OBJ_RE = re.compile(r'\{\s*date:\s*"(\d{1,2}-\d{1,2}-\d{4})"(.*?)\}', re.S)
JS_FIELD_RE = re.compile(r'(\w+):\s*"([^"]*)"')

SBP_WAC_SLUG = "weighted-average-customer-exchange-rates"
SBP_INDEX = "https://www.sbp.org.pk/economic-data/get-economic-data-by-cat-external?slug=" + SBP_WAC_SLUG


def archive_from_html(html: str) -> dict[date, dict[str, str]]:
    """Return {week_end: {field: absolute_url}} from the JS archive array in the page."""
    out: dict[date, dict[str, str]] = {}
    for d, body in JS_OBJ_RE.findall(html):
        wk = datetime.strptime(d, "%d-%m-%Y").date()
        out[wk] = {k: urljoin(PBS_BASE, v) for k, v in JS_FIELD_RE.findall(body) if v}
    return dict(sorted(out.items()))


def annex_excel_url(fields: dict[str, str]) -> str | None:
    """The Excel Annex sits in `annexureExcel`, or (older weeks) directly in `annexure`."""
    for key in ("annexureExcel", "annexure"):
        u = fields.get(key, "")
        if u.lower().endswith(".xlsx") and "/Annex_" in u:
            return u
    return None


def annex_links_from_html(html: str) -> dict[date, str]:
    """Return {week_end: xlsx_url} for every week that has an Excel Annex."""
    return {wk: u for wk, f in archive_from_html(html).items() if (u := annex_excel_url(f))}


def pbs_archive(http: httpx.Client) -> dict[date, dict[str, str]]:
    resp = dl.get(PBS_PAGE, http)
    resp.raise_for_status()
    return archive_from_html(resp.text)


def pbs_annex_index(http: httpx.Client) -> dict[date, str]:
    return {wk: u for wk, f in pbs_archive(http).items() if (u := annex_excel_url(f))}


def probe_thursdays(http: httpx.Client, start: date, max_misses: int = 8) -> dict[date, str]:
    """Fallback discovery: every Thursday going back from `start`."""
    first = start - timedelta(days=(start.weekday() - 3) % 7)
    weeks = [first - timedelta(days=7 * i) for i in range(400)]
    return probe_weeks(http, weeks, max_misses)


def probe_weeks(http: httpx.Client, weeks: list[date], max_misses: int = 8) -> dict[date, str]:
    """Try Annex_DD.MM.YYYY.xlsx for each week (newest first); stop after N misses in a row."""
    found: dict[date, str] = {}
    misses = 0
    for d in sorted(weeks, reverse=True):
        if misses >= max_misses:
            break
        url = f"{PBS_UPLOADS}Annex_{d:%d.%m.%Y}.xlsx"
        resp = dl.get(url, http)
        if resp.status_code == 200 and dl.check_magic(resp.content, ".xlsx"):
            found[d] = url
            misses = 0
        else:
            misses += 1
    return dict(sorted(found.items()))


def sbp_index_from_json(payload: dict) -> dict[date, str]:
    """Return {rate_date: pdf_url} from the SBP archive JSON."""
    daily = payload["exchange-rates"][SBP_WAC_SLUG]["daily"]
    out: dict[date, str] = {}
    for year_rows in daily.values():
        for r in year_rows:
            att = r.get("attachment") or {}
            url = att.get("url")
            if url and url.lower().endswith(".pdf"):
                out[datetime.strptime(r["date"], "%Y-%m-%d").date()] = url
    return dict(sorted(out.items()))


SBP_INDEX_CACHE = dl.SBP_DIR / "_index_weighted-average-customer-exchange-rates.json"


def sbp_fx_index(http: httpx.Client) -> dict[date, str]:
    """Fetch the SBP archive index. SBP's Cloudflare sometimes answers 403 to non-browser
    clients on this endpoint; then we use the cached copy in data/raw/sbp_fx/ (if any)
    instead of trying to get around the block."""
    resp = dl.get(SBP_INDEX, http)
    if resp.status_code == 200:
        SBP_INDEX_CACHE.parent.mkdir(parents=True, exist_ok=True)
        SBP_INDEX_CACHE.write_bytes(resp.content)
        return sbp_index_from_json(resp.json())
    if SBP_INDEX_CACHE.exists():
        print(f"  SBP index returned HTTP {resp.status_code}; using cached {SBP_INDEX_CACHE.name}")
        return sbp_index_from_json(json.loads(SBP_INDEX_CACHE.read_text(encoding="utf-8")))
    resp.raise_for_status()
    raise dl.DownloadError(f"SBP index: HTTP {resp.status_code}")


SBP_DOC_BASE = "https://www.sbp.org.pk/assets/document/weighted-average-customer-exchange-rates-"


def sbp_candidate_names(d: date) -> list[str]:
    """File names SBP has used for this sheet since 2025, most recent convention first."""
    full, abbr = d.strftime("%B"), d.strftime("%b")
    stems = [f"{d:%d}-{full}-{d:%Y}", f"{d:%d}-{full.lower()}-{d:%Y}",
             f"{d:%d}-{abbr}-{d:%y}", f"{d:%d}-{abbr}-{d:%Y}"]
    return [f"{SBP_DOC_BASE.rsplit('/', 1)[1]}{s}.pdf" for s in stems]


def sbp_local_file(d: date, fx_dir=None):
    """An already-downloaded FX PDF for date d, whatever naming variant it used."""
    fx_dir = fx_dir or dl.SBP_DIR
    if not fx_dir.exists():
        return None
    wanted = {n.lower() for n in sbp_candidate_names(d)}
    return next((p for p in fx_dir.glob("*.pdf") if p.name.lower() in wanted), None)


def probe_sbp_for_week(http: httpx.Client, week_end: date, max_days_back: int = 4):
    """Fallback when the SBP index is unavailable: try the known naming variants for the
    week_end and the previous few working days. At most 4 requests per day tried."""
    for k in range(max_days_back + 1):
        d = week_end - timedelta(days=k)
        if d.weekday() >= 5:  # SBP publishes on working days only
            continue
        if local := sbp_local_file(d):
            return local
        for name in sbp_candidate_names(d):
            try:
                return dl.fetch(SBP_DOC_BASE.rsplit("/", 1)[0] + "/" + name, dl.SBP_DIR, http)
            except (dl.DownloadError, httpx.HTTPError):
                continue
    return None


def closest_on_or_before(index: dict[date, str], target: date, max_days: int = 7) -> date | None:
    for k in range(max_days + 1):
        d = target - timedelta(days=k)
        if d in index:
            return d
    return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="List / download available source files")
    p.add_argument("--download", action="store_true", help="download what was found")
    p.add_argument("--probe", action="store_true", help="use the Thursday-probe fallback for PBS")
    args = p.parse_args(argv)

    with dl.client() as http:
        if args.probe:
            pbs = probe_thursdays(http, date.today())
        else:
            archive = pbs_archive(http)
            pbs = {wk: u for wk, f in archive.items() if (u := annex_excel_url(f))}
            pdf_only = [wk for wk in archive if wk not in pbs]
            print(f"PBS archive weeks: {len(archive)}  ({min(archive)} .. {max(archive)})")
            print(f"  PDF-only weeks: {len(pdf_only)}; probing them for a hidden .xlsx ...")
            extra = probe_weeks(http, pdf_only)
            print(f"  hidden Excel files found by probing: {len(extra)} {sorted(map(str, extra))}")
            pbs.update(extra)
            pbs = dict(sorted(pbs.items()))
        print(f"PBS Excel Annex weeks: {len(pbs)}", end="")
        if pbs:
            print(f"  ({min(pbs)} .. {max(pbs)})")
            non_thu = [d for d in pbs if d.weekday() != 3]
            print(f"  weeks not ending on Thursday: {', '.join(map(str, non_thu)) or 'none'}")
        try:
            sbp = sbp_fx_index(http)
            print(f"SBP FX PDFs listed: {len(sbp)}  ({min(sbp)} .. {max(sbp)})")
        except (dl.DownloadError, httpx.HTTPError) as e:
            sbp = {}
            print(f"SBP index unavailable ({e}); falling back to known file-name patterns")

        if not args.download:
            return 0

        failed = []
        for d, url in pbs.items():
            try:
                dl.fetch(url, dl.PBS_DIR, http)
            except (dl.DownloadError, httpx.HTTPError) as e:
                failed.append(str(e))

        # one FX file per price week: the week_end or the closest earlier day
        fx_missing = []
        for wk in pbs:
            if not sbp:
                if probe_sbp_for_week(http, wk) is None:
                    fx_missing.append(wk)
                continue
            d = closest_on_or_before(sbp, wk)
            if d is None:
                fx_missing.append(wk)
                continue
            try:
                dl.fetch(sbp[d], dl.SBP_DIR, http)
            except (dl.DownloadError, httpx.HTTPError) as e:
                failed.append(str(e))
        print(f"downloads failed: {len(failed)}")
        for f in failed:
            print("  ", f)
        if fx_missing:
            print("price weeks with no FX file within 7 days:", ", ".join(map(str, fx_missing)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
