-- national average per item and week = mean of city average prices (not_reported excluded),
-- joined to the USD sell rate of that day (or the closest earlier working day, max 7 days)
with nat as (
    select week_end, item_no,
           avg(price_avg)       as national_avg_price,
           count(price_avg)     as cities_reporting
    from {{ ref('fct_city_price') }}
    where status = 'ok'
    group by 1, 2
),
usd as (
    select rate_date, sell_pkr as usd_sell_pkr
    from {{ ref('stg_fx_daily') }}
    where currency = 'USD'
),
nat_fx as (
    select n.*, u.rate_date as fx_rate_date, u.usd_sell_pkr
    from nat n
    left join usd u
      on u.rate_date <= n.week_end and u.rate_date >= n.week_end - interval 7 day
    qualify row_number() over (partition by n.week_end, n.item_no order by u.rate_date desc nulls last) = 1
)
select
    f.week_end,
    f.item_no,
    i.item,
    i.unit,
    round(f.national_avg_price, 2)  as national_avg_price,
    f.cities_reporting,
    f.fx_rate_date,
    f.usd_sell_pkr,
    round(f.national_avg_price / f.usd_sell_pkr, 4) as national_avg_price_usd,
    round(100.0 * (f.national_avg_price
          / lag(f.national_avg_price) over (partition by f.item_no order by f.week_end) - 1), 2)
                                    as wow_pct_change
from nat_fx f
join {{ ref('dim_item') }} i using (item_no)
