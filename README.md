# pk-price-pipeline

[![Live demo](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://pk-price-pipeline-hxcqcmgr9uclyh7pcakkjh.streamlit.app/)
[![tests](https://github.com/tayyabrasheed1/pk-price-pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/tayyabrasheed1/pk-price-pipeline/actions/workflows/tests.yml)
[![weekly pipeline](https://github.com/tayyabrasheed1/pk-price-pipeline/actions/workflows/weekly-pipeline.yml/badge.svg)](https://github.com/tayyabrasheed1/pk-price-pipeline/actions/workflows/weekly-pipeline.yml)

**Weekly prices of 51 essential items in 17 Pakistani cities, cleaned, validated and joined to the rupee exchange rate.**
Every week the Pakistan Bureau of Statistics (PBS) publishes the Sensitive Price Indicator (SPI) as an Excel
workbook, and every working day the State Bank of Pakistan (SBP) publishes customer exchange rates as a PDF.
This project downloads both politely, parses them into tidy tables, quarantines anything suspicious instead of
silently dropping it, loads everything into DuckDB/Parquet, models it with dbt and serves a Streamlit dashboard.
The same raw files also feed an **Azure lakehouse**: ADLS Gen2 plus a weekly Databricks job that builds
Bronze/Silver/Gold Delta tables with PySpark, deployed with Bicep and a Databricks Asset Bundle.

**Live dashboard:** https://pk-price-pipeline-hxcqcmgr9uclyh7pcakkjh.streamlit.app/

![Pipeline overview](docs/img/pipeline.png)

## Dashboard

| Overview | Cities & items |
|---|---|
| ![Overview: national average price trend for a selected item](docs/img/overview.png) | ![Heatmap of city prices vs national average](docs/img/cities.png) |
| **Rupee vs prices** | **Pipeline health** |
| ![USD/PKR next to an item's national average](docs/img/rupee.png) | ![Files parsed, validation and missing cells per week](docs/img/health.png) |

## Quick start (3 commands)

```bash
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"   # 1. install  (Linux/macOS: .venv/bin/pip)
.venv/Scripts/python scripts/run_all.py                          # 2. download -> load -> dbt build
.venv/Scripts/streamlit run app/dashboard.py                     # 3. open the dashboard
```

`make install`, `make pipeline`, `make dashboard` and `make test` do the same on systems with `make`.
`scripts/run_all.py --offline` re-runs load + dbt without touching the network.

## Automation

A scheduled GitHub Actions workflow ([weekly-pipeline.yml](.github/workflows/weekly-pipeline.yml)) runs every
Saturday at 06:00 UTC, after PBS publishes the week's SPI:

1. restores `data/raw/` and the DuckDB file from the Actions cache, so nothing is downloaded twice;
2. runs `scripts/run_all.py`: discover → download new files → parse/validate/load → `dbt build` → publish;
3. runs the test suite;
4. logs in to Azure with OIDC and uploads new raw files to ADLS (see [Phase 2](#phase-2-azure-lakehouse-spark--delta-lake-on-databricks));
5. commits the refreshed dashboard snapshot (`data/published/*.parquet`, ~170 KB) if anything changed.

The dashboard reads that committed snapshot when no local database exists, so the hosted copy on Streamlit
Community Cloud redeploys with fresh data after every weekly commit.

## Architecture

```mermaid
flowchart LR
    PBS["PBS weekly SPI<br/>Annex .xlsx"] --> RAW["data/raw<br/>(cached, immutable)<br/>+ manifest.csv"]
    SBP["SBP daily FX<br/>.pdf"] --> RAW
    RAW --> PARSE["parsers<br/>pandas · openpyxl · pdfplumber"]
    PARSE --> VAL{"validation"}
    VAL -- ok / not_reported --> DB[("DuckDB + Parquet")]
    VAL -- failed --> Q[("quarantine")] --> DB
    DB --> DBT["dbt<br/>staging → marts + tests"] --> APP["Streamlit + Plotly"]
```

More detail per layer: [docs/architecture.md](docs/architecture.md).

## The numbers (queried from `data/prices.duckdb`, run of 2 Dec 2026)

| | |
|---|---|
| Files downloaded (manifest) | 121 (60 PBS Annex workbooks, 1 SPI report, 60 SBP FX PDFs) |
| Files parsed / failed | 120 / 0 (100 %) |
| Weeks covered | 60 weeks, 17 Jul 2025 → 26 Nov 2026 |
| Price rows (week × city × item) | 52,020 = 60 × 17 × 51; every week complete |
| Rows passing validation | 100 % (0 rows quarantined, prices or FX) |
| Cells not reported (0/0/0 → NULL) | 181 (0.35 %) |
| FX rows | 600 (10 currencies × 60 price weeks) |
| dbt | 7 models + 1 seed, 24 data tests: `PASS=32 ERROR=0` |
| pytest | 27 tests, fixtures only, no network |

## Things that broke (and what we did)

- **Merged city headers.** In `Appendix-A` a city name like `Islamabad (01)` sits only above the first of its
  three MIN/AVG/MAX columns. The sheet is 3 stacked blocks (7 + 7 + 3 cities), and the last block also carries
  National Average, % change and yearly-average columns. The parser reads the raw grid (`header=None`), takes
  only headers matching `Name (NN)` and raises `LayoutError` if it doesn't find 17 cities × 51 items.
- **0/0/0 means "missing", not "free".** These rows are stored as `not_reported` with NULL prices.
  Counting zeros is misleading: the 12 Nov 2026 sheet has 39 zero cells, but 30 of them are 0 % entries in
  the "% change" / yearly columns. Only 9 zero cells (3 triples, Rice IRRI in Gujranwala, Sialkot and
  Lahore) are missing prices.
- **The PBS archive is loaded by JavaScript.** The "table" is a JS array of
  `{date, annexure, report, annexureExcel, reportExcel}` objects embedded in the page, with relative URLs.
  It lists 160 weeks back to Jul 2023, but only 60 have Excel files. The 4 oldest Excel weeks keep the
  `.xlsx` in the `annexure` field, not in `annexureExcel`. Probing the 100 PDF-only weeks for a hidden
  `.xlsx` found nothing (stopped after 8 misses).
- **Weeks don't always end on Thursday.** 2025-12-24, 2026-02-04, 2026-03-11 and 2026-03-18 are
  Wednesdays, so the "PRICES ON" date in the file is used, never an assumed weekday.
- **SBP moved its site.** The old `ecodata/rates/m2m/...` URLs now answer **HTTP 200 with an HTML page**
  (a soft 404). The magic-byte check caught this. The new files live under `/assets/document/` and the names
  are inconsistent: `-12-November-2026.pdf`, `-04-Feb-26.pdf`, even `-01-Decemeber-2026.pdf`. So URLs are
  taken from SBP's JSON archive index, never guessed.
- **Cloudflare 403 on the SBP index.** The JSON index answers curl but returns 403 to the Python client.
  The pipeline doesn't try to disguise itself. It falls back to a cached copy of the index in
  `data/raw/sbp_fx/`. The PDFs themselves download fine.
- **pdfplumber splits digits.** `276.2975` comes out as `2 76.2975`, so whitespace is stripped inside cells.
- **FX holidays.** 2026-01-01 and 2026-02-19 have no SBP sheet, so the closest earlier working day is used,
  and the mart records which date (`fx_rate_date`).
- **Item names drift.** Item 42 changed from "Gas Charges upto 3.3719 MMBTU" to "Gas Charges for Q1";
  `dim_item` keeps the latest name per `item_no`.
- **pandas NaN is not Spark NULL.** Passing a pandas frame to `createDataFrame` kept `NaN` in the
  not-reported price columns (so `IS NULL` checks failed) and broke on pandas timestamps. Bronze now converts
  every value to a plain Python value first, mapping NaN/NaT to `None`.
- **Databricks CLI login on a new workspace.** With `azure-cli` auth, the CLI couldn't find the tenant from
  a just-created workspace URL (`load tenant id: parse "": empty url`), and then reported "Did not find
  workspace" for as long as we waited. The cause: the login was a personal Microsoft account added as a guest
  (`live.com#...`), and Databricks only adds such a user to a new workspace on their first *browser* login.
  The deploy script now passes `ARM_TENANT_ID`, and tells you to open the workspace once if it won't answer.
- **Bundle variables don't work in config keys.** The cluster's
  `fs.azure.account.key.${var.storage_account}.dfs.core.windows.net` setting was deployed with the
  `${var...}` text left as-is, so Spark had no key for the real account ("Invalid configuration value
  detected for fs.azure.account.key"). The secret now reaches the cluster as an environment variable, and
  the job sets the account-specific setting itself ([spark/storage.py](src/pkprices/spark/storage.py)).
- **VM stockout.** `Standard_DS3_v2` was out of capacity in East US (`SkuNotAvailable`) even though the
  quota allowed it, so the job cluster now uses `Standard_D4ds_v4`.
- **Tooling quirks.** `weeks` is a reserved word in this DuckDB version, and its relation objects no longer
  have `fetchone()`. Only Python 3.14 was installed locally, so CI pins 3.11, the project's minimum.

## Phase 2: Azure lakehouse (Spark + Delta Lake on Databricks)

The same raw files also feed a medallion lakehouse on Azure. The pandas/DuckDB pipeline stays as the
dashboard's source. The lakehouse runs the same parsers and the same business rules at cloud scale.

```mermaid
flowchart LR
    GHA["GitHub Actions<br/>(weekly, OIDC login)"] -- new raw files --> RAW[("ADLS Gen2<br/>container: raw")]
    RAW --> B["Bronze<br/>parsed rows + file_log"]
    B --> S["Silver<br/>validated, MERGEd,<br/>quarantine"]
    S --> G["Gold<br/>dims + mart<br/>+ 8 DQ checks"]
    subgraph DBX["Databricks job (Sat 08:00 UTC, single node)"]
        B
        S
        G
    end
    G --> LAKE[("ADLS Gen2<br/>container: lake<br/>Delta tables")]
```

| Layer | Code | What it does |
|---|---|---|
| Bronze | [spark/bronze.py](src/pkprices/spark/bronze.py) | Lists new Excel/PDF files in `raw/`, runs the existing parsers, appends rows with their `status`. A `file_log` table makes it incremental: only new or failed files are parsed again. Re-parsing a file replaces its rows, so there are no duplicates. |
| Silver | [spark/silver.py](src/pkprices/spark/silver.py) | Splits valid rows from quarantined ones, keeps the latest row per business key, and `MERGE`s into `city_price` and `fx_daily`. Also builds `week_completeness`. |
| Gold | [spark/gold.py](src/pkprices/spark/gold.py) | `dim_city`, `dim_item` and `mart_weekly_prices_fx` (the same logic as the dbt mart), then runs 8 data-quality checks. If any check fails, the job fails, so a bad week never reaches Gold. |

**First cloud run (2 Dec 2026, about 7 minutes on one `Standard_D4ds_v4` node).** The numbers match
the local DuckDB pipeline exactly:

| Layer | Result |
|---|---|
| Bronze | 60/60 PBS workbooks → 52,020 price rows; 60/60 SBP PDFs → 600 FX rows; 0 failed files |
| Silver | 52,020 price rows, 600 FX rows, 0 quarantined |
| Gold | 17 cities, 51 items, 3,060 mart rows (60 weeks × 51 items), 8/8 data-quality checks passed |

![Databricks job run: bronze, silver and gold tasks all succeeded in 6m 39s](docs/img/databricks-job.png)

<img src="docs/img/databricks-gold-output.png" alt="Gold task output: 17 cities, 51 items, 3,060 mart rows, 8 data-quality checks passed" width="420">

What the run left in ADLS (listed with `az storage fs`). Every table is a Delta folder with a `_delta_log/`:

```
raw/                         lake/
├── pbs_spi/   60 .xlsx      ├── bronze/  city_price · fx_daily · file_log
└── sbp_fx/    60 .pdf       ├── silver/  city_price · fx_daily · quarantine · quarantine_fx · week_completeness
                             └── gold/    dim_city · dim_item · mart_weekly_prices_fx
```

<img src="docs/img/adls-lake-gold.png" alt="Azure Storage browser: lake / gold container with the dim_city, dim_item and mart_weekly_prices_fx Delta tables" width="520">

**Infrastructure as code.** [cloud/infra/main.bicep](cloud/infra/main.bicep) creates the storage account,
a Premium Databricks workspace and a managed identity. [databricks.yml](databricks.yml) is a Databricks
Asset Bundle: it builds the `pkprices` wheel and deploys the three-task job.
[cloud/deploy.ps1](cloud/deploy.ps1) does the whole setup in one command, and
[cloud/destroy.ps1](cloud/destroy.ps1) removes everything.

**No secrets in GitHub.** The weekly workflow logs in to Azure with OpenID Connect (a federated credential
on the managed identity, limited to `main` of this repo). It can only write blobs to this storage account.
The repo stores four non-secret IDs as variables. The storage key Databricks uses is kept in a Databricks
secret scope.

**Cost.** Storage is a few MB. The cluster is a single 4-vCPU node that exists only while the job runs
(about 10 minutes a week). The workspace is created without NAT gateway, which would otherwise cost about
$1/day when idle.

**Tested without Azure.** [tests/test_spark_lakehouse.py](tests/test_spark_lakehouse.py) runs Bronze →
Silver → Gold on a local Spark + Delta session in CI, including re-runs (idempotency) and a failing
data-quality check.

```powershell
az login
./cloud/deploy.ps1 -Location eastus                              # infra, raw upload, job, repo variables
databricks bundle run lakehouse --var="storage_account=<name>"   # run once now (the script prints this)
./cloud/destroy.ps1                                              # delete everything, stop all costs
```

### Why both pandas/DuckDB and Spark?
The whole dataset is ~52 k rows and a few MB, so pandas plus an embedded DuckDB file is the right tool for
the dashboard: fast, free, and it runs on a laptop and in CI. The Spark lakehouse shows the same pipeline in
the shape it would take once the 100 older PDF weeks, monthly CPI and more sources are added. It also
reuses the same parsers, so the two paths can't drift apart.

## Known limits

- Only weeks with an Excel Annex are loaded (from Jul 2025). The 100 older weeks exist only as PDFs and
  aren't parsed yet.
- The national average is the plain mean of city averages; PBS's own national average may use weights.
- FX is the SBP *weighted-average customer* rate (an indicative estimate), not the interbank rate.
- The province mapping for cities is a hand-maintained seed.
- When Cloudflare blocks the SBP index, the cached index is used, so newly published FX days only appear
  after the cache is refreshed.
- The dashboard shows correlation between prices and the rupee, not causation.
- The weekly schedule depends on GitHub Actions; if SBP blocks GitHub's servers, FX files are found by trying
  SBP's known file-name patterns, which may miss a new naming convention.

## Layout

```
src/pkprices/         download.py, discover.py, load.py, parsers/, azure_upload.py
src/pkprices/spark/   lakehouse jobs: bronze.py, silver.py, gold.py, jobs.py (entry point)
tests/                pytest + fixtures (real PBS workbook and SBP PDF), incl. local Spark tests
dbt_project/          dbt-duckdb project (profiles.yml inside)
app/dashboard.py      Streamlit dashboard
scripts/run_all.py    one-command pipeline
cloud/                Bicep infrastructure, deploy.ps1 / destroy.ps1
databricks.yml        Databricks Asset Bundle (wheel + weekly job)
data/                 raw/ + prices.duckdb + parquet/ (git-ignored), manifest.csv, published/ (dashboard snapshot)
```
