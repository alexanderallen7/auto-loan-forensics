-- The same cash by lender, kind of pool and year sold, without the bands. Nothing here had to be put together, so
-- returns by lender and by year are exact.
select
    f.lender,
    f.credit_group,
    f.sale_year as year_sold,
    f.age as months_since_cutoff,
    {{ cash_columns('f') }}
from {{ ref('int_cohort_flows') }} as f
group by f.lender, f.credit_group, f.sale_year, f.age
