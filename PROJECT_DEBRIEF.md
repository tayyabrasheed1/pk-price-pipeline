# Project debrief: pk-price-pipeline

What was built, what was learned from the real data, and what comes next.

## Scope (Phase 1)
- Sources: PBS weekly SPI "Annex" workbooks (sheet `Appendix-A`), SBP daily
  Weighted Average Customer Exchange Rates PDFs.
- Stack: Python 3.11+ (httpx, pandas, openpyxl, pdfplumber, pydantic), DuckDB + Parquet,
  dbt-duckdb, Streamlit + Plotly, pytest.
- Weekly GitHub Actions schedule; dashboard hosted on Streamlit Community Cloud.

## Scope (Phase 2)
- Medallion lakehouse on Azure: ADLS Gen2 (`raw`, `lake`) → Databricks job with three PySpark tasks
  (Bronze → Silver → Gold) writing Delta Lake tables, reusing the Phase 1 parsers.
- Infrastructure as code (Bicep), Databricks Asset Bundle for the wheel and job, one-command
  `cloud/deploy.ps1` / `cloud/destroy.ps1`.
- GitHub Actions uploads new raw files with OIDC (no stored secrets); Databricks runs two hours later.
- Gold runs 8 data-quality checks and fails the job instead of publishing a bad week.
- Local Spark + Delta tests in CI, so the lakehouse logic is tested without Azure.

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

### Phase 2 lessons
- pandas `NaN` survives `spark.createDataFrame` as `NaN`, not `NULL`, so not-reported prices failed
  `IS NULL` checks. Values are converted to plain Python (`NaN`/`NaT` → `None`) before Spark sees them.
- Idempotency had to be designed in at every layer: Bronze replaces rows by `source_file`, Silver
  `MERGE`s on the business key, Gold overwrites. Re-running the job never duplicates data.
- Azure Free Trial / Student subscriptions allow only 4 vCPUs per region. A single-node 4-vCPU job cluster
  fits exactly. The first choice, `Standard_DS3_v2`, failed with `SkuNotAvailable` (an East US capacity
  stockout, not a quota problem), so the job uses `Standard_D4ds_v4`. Disabling "No Public IP" avoids an always-on NAT gateway.
- A just-created Databricks workspace can't be reached through the CLI's `azure-cli` login until the
  tenant ID is given explicitly. A personal Microsoft account added as a guest also has to open the
  workspace once in a browser before the API recognises it ("Did not find workspace with specified org ID").

## Next steps
- Parse the 100 older PDF-only weeks (format-change story).
- Add monthly CPI and reconcile against SBP EasyData.
- Point the dashboard (or a SQL warehouse) at the Gold Delta tables.
- Replace the storage-key secret with Unity Catalog external locations and a managed identity.

See the README "Things that broke" section for the full list of problems hit during the build.
