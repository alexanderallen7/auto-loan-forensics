-- How many loans each group of a lender, kind of pool, year sold, rate band and score band started with.
select
    lender,
    credit_group,
    sale_year,
    rate_band,
    score_band,
    {{ total('loans') }} as loans
from {{ ref('int_cohort_flows') }}
group by lender, credit_group, sale_year, rate_band, score_band
