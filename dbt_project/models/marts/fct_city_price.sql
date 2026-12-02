select
    week_end, city_code, item_no,
    price_min, price_avg, price_max,
    status, source_file, loaded_at
from {{ ref('stg_city_price') }}
where status in ('ok', 'not_reported')
