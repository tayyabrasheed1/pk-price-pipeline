select
    cast(week_end as date)            as week_end,
    lpad(trim(city_code), 2, '0')     as city_code,
    trim(city)                        as city,
    cast(item_no as integer)          as item_no,
    trim(item)                        as item,
    trim(unit)                        as unit,
    cast(price_min as double)         as price_min,
    cast(price_avg as double)         as price_avg,
    cast(price_max as double)         as price_max,
    lower(trim(status))               as status,
    source_file,
    loaded_at
from {{ source('raw', 'fct_city_price') }}
