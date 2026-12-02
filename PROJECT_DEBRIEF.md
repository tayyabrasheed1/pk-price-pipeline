# Project debrief: pk-price-pipeline

What was built, what was learned from the real data, and what comes next.

## Scope (Phase 1)
- Sources: PBS weekly SPI "Annex" workbooks (sheet `Appendix-A`), SBP daily
  Weighted Average Customer Exchange Rates PDFs.
- Stack: Python 3.11+ (httpx, pandas, openpyxl, pdfplumber, pydantic), DuckDB + Parquet,
  dbt-duckdb, Streamlit + Plotly, pytest.
- Phase 2 (future work): PySpark / Azure.

## Findings

### How far back do the Excel files go?
**17 Jul 2025.** The PBS archive lists 160 weeks (13 Jul 2023 to 26 Nov 2026), but only 60 weeks
(17 Jul 2025 to 26 Nov 2026) have an Excel Annex. The other 100 weeks are PDF-only, and probing them
for an `.xlsx` found nothing. The Excel series has gaps (e.g. Aug-Sep 2025, 28 May and 25 Jun 2026).

### Other findings
- The 12 Nov 2026 workbook has 39 zero cells, but only 3 are missing prices (0/0/0 MIN/AVG/MAX
  triples). The other 30 are 0 % entries in the "% change" and yearly-average columns, so counting zeros
  overstates missing data.
- SPI weeks usually end on Thursday, but 4 of 60 end on Wednesday; the date inside the file is authoritative.
- SBP FX: the 10-currency buy/sell sheet is "Weighted Average Customer Exchange Rates", now under
  `/assets/document/` with irregular names; the JSON archive index is the reliable source of URLs.
  Cloudflare returns 403 to the Python client for that index; a cached copy is used rather than evading it.
- All 60 weeks parse cleanly: 52,020 rows, 0 quarantined, 181 not_reported cells.

## Next steps
- Parse the 100 older PDF-only weeks (format-change story).
- Add monthly CPI and reconcile against SBP EasyData.
- Schedule a weekly GitHub Action.
- Phase 2: PySpark + Azure.

See the README "Things that broke" section for the full list of problems hit during the build.
