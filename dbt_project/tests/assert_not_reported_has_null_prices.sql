-- not_reported must never carry prices (0/0/0 is stored as NULL, never as 0)
select *
from {{ ref('fct_city_price') }}
where status = 'not_reported'
  and (price_min is not null or price_avg is not null or price_max is not null)
