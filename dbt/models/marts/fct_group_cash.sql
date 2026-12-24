-- Cash by months since the cutoff, for the yearly return after losses. Each group started with at least 30 loans.
select
    p.shown_lender as lender,
    p.shown_credit_group as credit_group,
    p.shown_sale_year as year_sold,
    cast(b.shown_rate_band as int) as rate_band,
    cast(b.shown_score_band as int) as score_band,
    f.age as months_since_cutoff,
    {{ cash_columns('f') }}
from {{ ref('int_cohort_flows') }} as f
inner join {{ ref('int_cohort_pools') }} as p
    on f.lender = p.lender and f.credit_group = p.credit_group and f.sale_year = p.sale_year and f.rate_band = p.rate_band and f.score_band = p.score_band
inner join {{ ref('int_cohort_bands') }} as b
    on p.shown_lender = b.lender and p.shown_credit_group = b.credit_group and p.shown_sale_year = b.sale_year and p.rate_band = b.rate_band and p.score_band = b.score_band
group by p.shown_lender, p.shown_credit_group, p.shown_sale_year, b.shown_rate_band, b.shown_score_band, f.age
