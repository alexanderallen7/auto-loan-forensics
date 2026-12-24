-- The groups after small ones went together, with how many loans each started with.
select
    shown_lender as lender,
    shown_credit_group as credit_group,
    shown_sale_year as sale_year,
    rate_band,
    score_band,
    {{ total('loans') }} as loans
from {{ ref('int_cohort_pools') }}
group by shown_lender, shown_credit_group, shown_sale_year, rate_band, score_band
