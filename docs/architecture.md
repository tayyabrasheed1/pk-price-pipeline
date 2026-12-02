# Architecture

```mermaid
flowchart LR
    subgraph Sources
        PBS["PBS price-statistics page<br/>(JS array of weekly files)"]
        SBP["SBP economic-data JSON index<br/>(daily FX PDFs)"]
    end
    subgraph Raw["data/raw (immutable, cached)"]
        R1["pbs_spi/Annex_DD.MM.YYYY.xlsx"]
        R2["sbp_fx/weighted-average-...pdf"]
        M["data/manifest.csv<br/>url, sha256, size, time, status"]
    end
    subgraph Parse["parsers (pandas / openpyxl / pdfplumber)"]
        P1["pbs_spi_excel.parse_appendix_a"]
        P2["sbp_fx_pdf.parse_fx_pdf"]
    end
    V{"validation<br/>0/0/0 â†’ not_reported<br/>min â‰¤ avg â‰¤ max, numeric,<br/>sell â‰¥ buy, 10 currencies"}
    Q[("quarantine / quarantine_fx<br/>+ file_errors")]
    DB[("DuckDB data/prices.duckdb<br/>+ Parquet data/parquet/")]
    DBT["dbt (dbt-duckdb)<br/>staging â†’ dims/facts â†’ marts<br/>+ tests"]
    APP["Streamlit + Plotly dashboard"]

    PBS --> R1
    SBP --> R2
    R1 --> M
    R2 --> M
    R1 --> P1 --> V
    R2 --> P2 --> V
    V -- ok / not_reported --> DB
    V -- failed --> Q
    Q --> DB
    DB --> DBT --> APP
```

## Layers

| Layer | Code | What it does |
|---|---|---|
| Discovery | `src/pkprices/discover.py` | PBS: parses the JS array embedded in the price-statistics page (`{date, annexure, annexureExcel, ...}`); fallback probes `Annex_DD.MM.YYYY.xlsx` week by week and stops after 8 misses. SBP: reads the public JSON archive index; if Cloudflare answers 403, uses the cached copy in `data/raw/sbp_fx/`. |
| Download | `src/pkprices/download.py` | httpx, one request at a time, 1.5 s apart, descriptive User-Agent, 2 retries with backoff, magic-byte check (an HTML error page is never saved as `.xlsx`/`.pdf`), never re-downloads, appends to `manifest.csv`. |
| Parse | `src/pkprices/parsers/` | Turns the raw grid into tidy rows. Layout surprises raise `LayoutError` / `FxLayoutError` with the file name instead of guessing. |
| Validate | inside the parsers | Each row gets a `status`: `ok`, `not_reported` (0/0/0 â†’ NULL prices) or `quarantine:<reason>`. Nothing is dropped. |
| Load | `src/pkprices/load.py` | Idempotent per source file and primary key. One bad file is logged in `file_errors` and the run continues. Writes `pipeline_runs`, `week_completeness`, `file_manifest`, and Parquet copies of every table. |
| Model | `dbt_project/` | `stg_*` views (cast/trim), `dim_city` (with province seed), `dim_item`, `fct_city_price`, `mart_weekly_prices_fx`, `mart_pipeline_health`; 24 data tests including a unique key, relationships and a min â‰¤ avg â‰¤ max singular test. Models live in schema `analytics`, raw tables in `main`. |
| Publish | `src/pkprices/publish.py` | Exports the 9 tables the dashboard reads to `data/published/*.parquet` (~170 KB, committed), so the dashboard runs without the raw files or the database. |
| Schedule | `.github/workflows/weekly-pipeline.yml` | Saturday 06:00 UTC: restore raw files + DB from the Actions cache, run the full pipeline and tests, commit the refreshed snapshot. |
| Cloud upload | `src/pkprices/azure_upload.py` | After the weekly run, uploads raw files that are not yet in ADLS (`raw/pbs_spi/`, `raw/sbp_fx/`). Uses `DefaultAzureCredential`: `az login` locally, OIDC in GitHub Actions. |
| Serve | `app/dashboard.py` | Reads the local DuckDB (read-only) or, when absent, the published Parquet snapshot; 4 pages, chart titles computed from the data. |

## Phase 2: Azure lakehouse

```mermaid
flowchart LR
    subgraph GH["GitHub Actions (Sat 06:00 UTC)"]
        UP["azure_upload.py<br/>OIDC â†’ managed identity"]
    end
    subgraph ADLS["ADLS Gen2 storage account"]
        RAW[("raw/<br/>pbs_spi/ Â· sbp_fx/")]
        BR[("lake/bronze/<br/>city_price Â· fx_daily Â· file_log")]
        SI[("lake/silver/<br/>city_price Â· fx_daily Â· quarantine*<br/>Â· week_completeness")]
        GO[("lake/gold/<br/>dim_city Â· dim_item<br/>Â· mart_weekly_prices_fx")]
    end
    subgraph DBX["Databricks job pkprices-lakehouse (Sat 08:00 UTC)"]
        T1["bronze task"] --> T2["silver task"] --> T3["gold task<br/>+ 8 DQ checks"]
    end
    UP --> RAW --> T1
    T1 --> BR --> T2
    T2 --> SI --> T3
    T3 --> GO
```

| Piece | File | Notes |
|---|---|---|
| Infrastructure | `cloud/infra/main.bicep` | Storage (HNS on, no public blob access, TLS 1.2), Premium Databricks workspace (no NAT gateway), user-assigned identity with a federated credential for `repo:<owner>/<repo>:ref:refs/heads/main`, Storage Blob Data Contributor for that identity and the deploying user. |
| Job definition | `databricks.yml` | Asset Bundle: builds the `pkprices` wheel and defines three `python_wheel_task`s on one single-node job cluster (DBR 15.4 LTS, `Standard_D4ds_v4`). The storage key comes from secret scope `pkprices`. |
| Entry point | `src/pkprices/spark/jobs.py` | `pkprices-lakehouse {bronze,silver,gold,all} --storage-account <name>`, or `--raw/--lake --local` for a local Spark session with Delta. |
| Deploy / teardown | `cloud/deploy.ps1`, `cloud/destroy.ps1` | Resource group â†’ Bicep â†’ secret scope â†’ initial raw upload â†’ bundle deploy â†’ GitHub repo variables. Destroy deletes the resource group and the variables. |
