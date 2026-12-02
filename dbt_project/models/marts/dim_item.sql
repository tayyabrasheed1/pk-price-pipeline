-- item names occasionally change (e.g. item 42 gas tariff wording); keep the latest
select item_no, item, unit
from {{ ref('stg_city_price') }}
qualify row_number() over (partition by item_no order by week_end desc) = 1
