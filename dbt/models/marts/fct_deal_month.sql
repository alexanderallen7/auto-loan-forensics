select
    m.deal,
    d.lender,
    d.credit_group,
    d.sale_year as year_sold,
    {{ month_end('m.period') }} as month_end,
    m.age as months_since_cutoff,
    -- The pool as it was sold, in the deal's first month only, so that it adds up over deals.
    case when row_number() over (partition by m.deal order by m.period) = 1 then {{ dollars('d.pool_cents') }} else 0 end as pool_sold,
    m.open_loans,
    {{ dollars('m.pool_end_cents') }} as pool_balance,
    {{ dollars('m.balance_cents') }} as loan_balance,
    {{ dollars('m.late_60_cents') }} as late_60_balance,
    {{ dollars('m.interest_cents') }} as interest,
    {{ dollars('m.principal_cents') }} as principal,
    {{ dollars('m.charged_off_cents') }} as charged_off,
    {{ dollars('m.recovered_cents') }} as recovered,
    {{ dollars('m.sold_first_cents') }} as sold_first,
    {{ dollars('m.net_loss_cents') }} as net_loss,
    {{ dollars('m.net_loss_to_date_cents') }} as net_loss_to_date,
    {{ dollars('m.planned_to_date_cents') }} as planned_net_loss_to_date,
    {{ dollars('m.planned_to_date_cents - lag(m.planned_to_date_cents, 1, cast(0 as bigint)) over (partition by m.deal order by m.period)') }} as planned_net_loss,
    m.filed as report_filed
from {{ ref('int_deal_months') }} as m
inner join {{ ref('int_deals') }} as d on m.deal = d.deal
