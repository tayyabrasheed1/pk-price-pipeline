select
    run_id,
    started_at,
    finished_at,
    files_seen,
    files_parsed,
    files_failed,
    round(100.0 * files_parsed / nullif(files_seen, 0), 1) as parse_success_pct,
    rows_loaded,
    rows_quarantined,
    round(100.0 * rows_loaded / nullif(rows_loaded + rows_quarantined, 0), 2) as validation_pass_pct
from {{ source('raw', 'pipeline_runs') }}
