-- Monthly cash on loans whose rate was not subsidized, in deals old enough to judge, at its true age.
-- A payment 1.4 months after the cutoff is split 60/40 between months 1 and 2, which moves no money and keeps its average date.
with flows as (

    select
        d.lender,
        d.credit_group,
        d.sale_year,
        g.rate_band,
        g.score_band,
        g.month,
        case when g.month = 0 then 0 else d.first_stretch_e4 + (g.month - 1) * 10000 end as age_e4,
        case when g.month = 0 then g.loans else 0 end as loans,
        case when g.month = 0 then g.balance_cents else 0 end as money_out,
        case when g.month = 0 then g.promised_cents else 0 end as promised,
        case when g.month = 0 then g.balance_cents * d.treasury_e6 else 0 end as treasury_total,
        case when g.month = 0 then 0 else g.interest_cents + g.principal_cents + g.bought_back_cents end as paid,
        case when g.month = 0 then 0 else {{ times_e6('g.recovered_cents', 'd.recovery_scale_e6') }} end as recovered,
        case when g.month = 0 then 0 else g.charged_off_cents end as charged_off,
        g.charged_off_loans,
        case when g.month = d.months then g.balance_cents - g.late_60_cents else 0 end as open_on_time,
        case when g.month = d.months then g.late_60_cents else 0 end as open_late
    from {{ ref('stg_group_months') }} as g
    inner join {{ ref('int_deals') }} as d on g.deal = d.deal
    where d.judged and g.subsidized = 0

),

split as (

    select lender, credit_group, sale_year, rate_band, score_band, {{ whole_div('age_e4', 10000) }} as age, 10000 - age_e4 % 10000 as part, loans, money_out, promised, treasury_total, charged_off_loans, paid, recovered, charged_off, open_on_time, open_late
    from flows
    union all
    select lender, credit_group, sale_year, rate_band, score_band, {{ whole_div('age_e4', 10000) }} + 1, age_e4 % 10000, 0, 0, 0, 0, 0, paid, recovered, charged_off, open_on_time, open_late
    from flows
    where age_e4 % 10000 > 0

)

-- The flows here are in ten-thousandths of a cent, so that the split is exact.
select
    lender,
    credit_group,
    sale_year,
    rate_band,
    score_band,
    cast(age as int) as age,
    {{ total('loans') }} as loans,
    {{ total('money_out') }} as money_out_cents,
    {{ total('promised') }} as promised_cents,
    {{ total('treasury_total') }} as treasury_total,
    {{ total('charged_off_loans') }} as charged_off_loans,
    {{ total('paid * part') }} as paid_e4,
    {{ total('recovered * part') }} as recovered_e4,
    {{ total('charged_off * part') }} as charged_off_e4,
    {{ total('open_on_time * part') }} as open_on_time_e4,
    {{ total('open_late * part') }} as open_late_e4
from split
group by lender, credit_group, sale_year, rate_band, score_band, age
