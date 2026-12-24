-- How many loans each lender, year, rate and score group started with.
select
    lender,
    sale_year,
    rate_band,
    score_band,
    {{ total('loans') }} as loans
from {{ ref('int_cohort_flows') }}
group by lender, sale_year, rate_band, score_band
