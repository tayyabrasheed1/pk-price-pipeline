with seen as (
    select city_code, any_value(city) as city
    from {{ ref('stg_city_price') }}
    group by 1
)
select s.city_code, s.city, p.province, p.lat, p.lon
from seen s
left join {{ ref('city_province') }} p using (city_code)
