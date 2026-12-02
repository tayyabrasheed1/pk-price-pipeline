"""Parser for SBP 'Weighted Average Customer Exchange Rates' daily PDFs.

Layout (1 page):
    Weighted Average Customer Exchange Rates as on 12-Nov-26
    CURRENCY | BUYING | SELLING
    AED      | 75.2313 | 75.3461     (pdfplumber splits digits: "7 5.2313")
    ... 10 currencies, quoted in PKR per 1 unit of foreign currency
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pdfplumber

CURRENCIES = ["AED", "AUD", "CAD", "CHF", "CNY", "EUR", "GBP", "JPY", "SAR", "USD"]

# full names seen in older SBP sheets -> ISO code
NAME_TO_ISO = {
    "U.A.E DIRHAM": "AED", "UAE DIRHAM": "AED", "DIRHAM": "AED",
    "AUSTRALIAN DOLLAR": "AUD", "CANADIAN DOLLAR": "CAD", "SWISS FRANC": "CHF",
    "CHINESE YUAN": "CNY", "YUAN": "CNY", "RENMINBI": "CNY", "EURO": "EUR",
    "POUND STERLING": "GBP", "U.K. POUND": "GBP", "UK POUND": "GBP",
    "JAPANESE YEN": "JPY", "YEN": "JPY", "SAUDI RIYAL": "SAR", "RIYAL": "SAR",
    "U.S. DOLLAR": "USD", "US DOLLAR": "USD", "DOLLAR": "USD",
}

TITLE_RE = re.compile(r"as\s+on\s*:?\s*(\d{1,2})\s*[-/ ]\s*([A-Za-z]{3,9}|\d{1,2})\s*[-/ ]\s*(\d{2,4})", re.I)

COLUMNS = ["rate_date", "currency", "buy", "sell", "status", "source_file", "loaded_at"]


class FxLayoutError(ValueError):
    """The PDF does not look like the SBP weighted-average customer rates sheet."""


def to_iso(name: str) -> str | None:
    n = " ".join(str(name).upper().split())
    if n in CURRENCIES:
        return n
    return NAME_TO_ISO.get(n)


def parse_title_date(text: str) -> date | None:
    m = TITLE_RE.search(text)
    if not m:
        return None
    d, mon, y = m.groups()
    year = int(y) + (2000 if len(y) == 2 else 0)
    if mon.isdigit():
        return date(year, int(mon), int(d))
    return datetime.strptime(f"{int(d)} {mon[:3].title()} {year}", "%d %b %Y").date()


def _num(cell) -> float | None:
    if cell is None:
        return None
    s = re.sub(r"[\s,]", "", str(cell))
    try:
        return float(s)
    except ValueError:
        return None


def parse_fx_pdf(path: str | Path) -> pd.DataFrame:
    """Return one row per currency. `status` is 'ok' or 'quarantine:<reason>'."""
    path = Path(path)
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        text = page.extract_text() or ""
        table = page.extract_table() or []

    rate_date = parse_title_date(text)
    if rate_date is None:
        raise FxLayoutError(f"{path.name}: no 'as on <date>' in title")

    rows = []
    for r in table:
        if not r or len(r) < 3:
            continue
        iso = to_iso(r[0] or "")
        if iso is None:
            continue  # header row or unknown label
        rows.append((iso, _num(r[1]), _num(r[2])))
    if not rows:
        raise FxLayoutError(f"{path.name}: no currency rows found in table")

    loaded_at = datetime.now(timezone.utc).replace(tzinfo=None)
    seen = [c for c, _, _ in rows]
    count_ok = sorted(seen) == CURRENCIES
    out = []
    for iso, buy, sell in rows:
        if buy is None or sell is None:
            status = "quarantine:non_numeric"
        elif buy <= 0 or sell <= 0:
            status = "quarantine:non_positive"
        elif sell < buy:
            status = "quarantine:sell_lt_buy"
        elif not count_ok:
            status = "quarantine:currency_count"
        else:
            status = "ok"
        out.append(dict(rate_date=rate_date, currency=iso, buy=buy, sell=sell, status=status,
                        source_file=path.name, loaded_at=loaded_at))
    df = pd.DataFrame(out, columns=COLUMNS)
    df["buy"] = df["buy"].astype("float64")
    df["sell"] = df["sell"].astype("float64")
    return df
