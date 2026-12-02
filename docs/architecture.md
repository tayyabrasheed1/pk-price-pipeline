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
    V{"validation<br/>0/0/0 → not_reported<br/>min ≤ avg ≤ max, numeric,<br/>sell ≥ buy, 10 currencies"}
    Q[("quarantine / quarantine_fx<br/>+ file_errors")]
    DB[("DuckDB data/prices.duckdb<br/>+ Parquet data/parquet/")]
    DBT["dbt (dbt-duckdb)<br/>staging → dims/facts → marts<br/>+ tests"]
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
| Validate | inside the parsers | Each row gets a `status`: `ok`, `not_reported` (0/0/0 → NULL prices) or `quarantine:<reason>`. Nothing is dropped. |
| Load | `src/pkprices/load.py` | Idempotent per source file and primary key. One bad file is logged in `file_errors` and the run continues. Writes `pipeline_runs`, `week_completeness`, `file_manifest`, and Parquet copies of every table. |
| Model | `dbt_project/` | `stg_*` views (cast/trim), `dim_city` (with province seed), `dim_item`, `fct_city_price`, `mart_weekly_prices_fx`, `mart_pipeline_health`; 24 data tests including a unique key, relationships and a min ≤ avg ≤ max singular test. Models live in schema `analytics`, raw tables in `main`. |
| Publish | `src/pkprices/publish.py` | Exports the 9 tables the dashboard reads to `data/published/*.parquet` (~170 KB, committed), so the dashboard runs without the raw files or the database. |
| Schedule | `.github/workflows/weekly-pipeline.yml` | Saturday 06:00 UTC: restore raw files + DB from the Actions cache, run the full pipeline and tests, commit the refreshed snapshot. |
| Serve | `app/dashboard.py` | Reads the local DuckDB (read-only) or, when absent, the published Parquet snapshot; 4 pages, chart titles computed from the data. |
