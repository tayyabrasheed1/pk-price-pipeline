"""Parser for the PBS weekly SPI 'Annex' workbook, sheet 'Appendix-A'.

Layout (3 stacked blocks, 7 + 7 + 3 cities):
    row  "SL." | | | "Islamabad (01)" | | | "Rawalpindi (02)" ...   <- city header (merged over 3 cols)
    row  "NO." | DESCRIPTION | UNIT | MIN | AVG | MAX | MIN ...
    row  1 | 2 | 3 | 4 | 5 ...                                       <- column numbers
    row        "PRICES ON DD-MM-YYYY"
    51 item rows: item_no | item | unit | min | avg | max | ...
The last block also carries National Average / % change / yearly average columns,
which are ignored.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

SHEET = "Appendix-A"
N_ITEMS = 51
N_CITIES = 17

CITY_RE = re.compile(r"^\s*(?P<city>[A-Za-z .'-]+?)\s*\(\s*(?P<code>\d{1,2})\s*\)\s*$")
DATE_RE = re.compile(r"PRICES\s+ON\s*:?\s*(\d{1,2})\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{2,4})", re.I)

COLUMNS = [
    "week_end", "city_code", "city", "item_no", "item", "unit",
    "price_min", "price_avg", "price_max", "status", "source_file", "loaded_at",
]

STATUS_OK = "ok"
STATUS_NOT_REPORTED = "not_reported"
STATUS_NON_NUMERIC = "quarantine:non_numeric"
STATUS_MIN_AVG_MAX = "quarantine:min_avg_max"


class LayoutError(ValueError):
    """The workbook does not look like the Appendix-A layout we know."""


def _parse_date(text: str) -> date | None:
    m = DATE_RE.search(text)
    if not m:
        return None
    d, mth, y = (int(x) for x in m.groups())
    if y < 100:
        y += 2000
    return date(y, mth, d)


def _to_number(v) -> float | None:
    """Return a float, or None if the cell isn't numeric. Blank -> NaN marker (None too)."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if s in {"", "-", "--"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _classify(mn, av, mx) -> tuple[str, tuple]:
    nums = tuple(_to_number(x) for x in (mn, av, mx))
    if any(n is None for n in nums):
        return STATUS_NON_NUMERIC, (None, None, None)
    if all(n == 0 for n in nums):
        return STATUS_NOT_REPORTED, (None, None, None)
    a, b, c = nums
    if not (0 < a <= b + 1e-9 and b <= c + 1e-9):
        return STATUS_MIN_AVG_MAX, nums
    return STATUS_OK, nums


def parse_appendix_a(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    try:
        grid = pd.read_excel(path, sheet_name=SHEET, header=None, dtype=object)
    except ValueError as e:  # missing sheet
        raise LayoutError(f"{path.name}: sheet {SHEET!r} not found ({e})") from e

    first_col = grid[0].astype(str).str.strip().str.upper()
    block_starts = list(grid.index[first_col.str.startswith("SL.")])
    if not block_starts:
        raise LayoutError(f"{path.name}: no rows starting with 'SL.' in {SHEET}; expected 3 blocks")

    loaded_at = datetime.now(timezone.utc).replace(tzinfo=None)
    out: list[dict] = []
    week_end: date | None = None

    for bi, start in enumerate(block_starts):
        end = block_starts[bi + 1] if bi + 1 < len(block_starts) else len(grid)
        block = grid.iloc[start:end]

        # cities: header cell sits above the first of its 3 columns (MIN, AVG, MAX)
        cities = []
        for col, v in grid.loc[start].items():
            if isinstance(v, str) and (m := CITY_RE.match(v)):
                cities.append((col, m["city"].strip(), f"{int(m['code']):02d}"))

        # date
        bdate = None
        for v in block.head(8).to_numpy().ravel():
            if isinstance(v, str) and (bdate := _parse_date(v)):
                break
        if bdate is None:
            raise LayoutError(f"{path.name}: block {bi + 1} has no 'PRICES ON <date>' cell")
        if week_end is None:
            week_end = bdate
        elif bdate != week_end:
            raise LayoutError(f"{path.name}: blocks disagree on date ({week_end} vs {bdate})")

        # item rows: first column is an integer 1..51 after the column-number row
        item_rows = []
        for ridx in range(start + 1, end):
            row = grid.loc[ridx]
            no = _to_number(row[0])
            desc = row[1]
            if no is not None and float(no).is_integer() and isinstance(desc, str) and desc.strip():
                item_rows.append(ridx)
        if len(item_rows) != N_ITEMS:
            raise LayoutError(
                f"{path.name}: block {bi + 1} has {len(item_rows)} item rows; expected {N_ITEMS}"
            )

        for ridx in item_rows:
            row = grid.loc[ridx]
            item_no = int(_to_number(row[0]))
            item = " ".join(str(row[1]).split())
            unit = " ".join(str(row[2]).split()) if pd.notna(row[2]) else None
            for col, city, code in cities:
                status, (mn, av, mx) = _classify(row[col], row[col + 1], row[col + 2])
                out.append(dict(
                    week_end=week_end, city_code=code, city=city, item_no=item_no,
                    item=item, unit=unit, price_min=mn, price_avg=av, price_max=mx,
                    status=status, source_file=path.name, loaded_at=loaded_at,
                ))

    df = pd.DataFrame(out, columns=COLUMNS)
    n_cities = df["city_code"].nunique()
    if n_cities != N_CITIES:
        raise LayoutError(f"{path.name}: found {n_cities} cities; expected {N_CITIES}")
    df["week_end"] = pd.to_datetime(df["week_end"]).dt.date
    for c in ("price_min", "price_avg", "price_max"):
        df[c] = df[c].astype("float64")
    return df
