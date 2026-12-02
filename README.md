# pk-price-pipeline

A small, end-to-end data-engineering pipeline for Pakistan's weekly consumer prices.
It downloads the Pakistan Bureau of Statistics (PBS) weekly Sensitive Price Indicator
(SPI) workbooks (51 essential items × 17 cities) and the State Bank of Pakistan (SBP)
daily customer exchange rates, parses and validates them (bad rows are quarantined,
never dropped), loads them into DuckDB/Parquet, models them with dbt and serves a
Streamlit dashboard.

_Full README follows in step 8._
