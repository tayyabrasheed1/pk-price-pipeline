select
    cast(rate_date as date)    as rate_date,
    upper(trim(currency))      as currency,
    cast(buy as double)        as buy_pkr,
    cast(sell as double)       as sell_pkr,
    lower(trim(status))        as status,
    source_file,
    loaded_at
from {{ source('raw', 'fct_fx_daily') }}
