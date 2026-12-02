-- ok rows must satisfy price_min <= price_avg <= price_max
select *
from {{ ref('fct_city_price') }}
where status = 'ok'
  and not (price_min <= price_avg and price_avg <= price_max)
