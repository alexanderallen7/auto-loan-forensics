-- Cash by months since the cutoff, for the yearly return after losses. Each group started with at least 30 loans.
select
    f.lender,
    f.credit_group,
    f.sale_year as year_sold,
    cast(b.shown_rate_band as int) as rate_band,
    cast(b.shown_score_band as int) as score_band,
    f.age as months_since_cutoff,
    {{ total('f.loans') }} as loans,
    {{ dollars(total('f.money_out_cents')) }} as money_out,
    {{ dollars(total('f.promised_cents')) }} as year_of_interest,
    {{ dollars(total('f.treasury_total')) }} / 1000000 as year_of_treasury,
    {{ total('f.charged_off_loans') }} as charged_off_loans,
    {{ dollars(total('f.paid_e4')) }} / 10000 as paid,
    {{ dollars(total('f.recovered_e4')) }} / 10000 as recovered,
    {{ dollars(total('f.charged_off_e4')) }} / 10000 as charged_off,
    {{ dollars(total('f.open_on_time_e4')) }} / 10000 as open_on_time,
    {{ dollars(total('f.open_late_e4')) }} / 10000 as open_late
from {{ ref('int_cohort_flows') }} as f
inner join {{ ref('int_cohort_bands') }} as b
    on f.lender = b.lender and f.credit_group = b.credit_group and f.sale_year = b.sale_year and f.rate_band = b.rate_band and f.score_band = b.score_band
group by f.lender, f.credit_group, f.sale_year, b.shown_rate_band, b.shown_score_band, f.age
