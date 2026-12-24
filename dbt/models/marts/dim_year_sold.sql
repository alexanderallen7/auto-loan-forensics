select
    sale_year as year_sold,
    count(*) as deals
from {{ ref('stg_deals') }}
group by sale_year
union all
select {{ several().sale_year }}, 0
