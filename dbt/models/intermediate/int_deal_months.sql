-- One row per deal and month: the deal's own report beside the loan files, and the loss the lender published for that age.
with both_sources as (

    select
        coalesce(r.deal, f.deal) as deal,
        coalesce(r.period, f.period) as period,
        r.filed,
        r.accession,
        r.charged_off_cents,
        r.net_loss_cents,
        r.cum_net_loss_cents,
        coalesce(r.pool_end_cents, f.balance_cents) as pool_end_cents,
        f.open_loans,
        f.balance_cents,
        f.late_60_cents,
        f.interest_cents,
        f.principal_cents,
        f.sold_first_cents
    from {{ ref('stg_deal_reports') }} as r
    full outer join (select * from {{ ref('stg_deal_files') }} where month > 0) as f
        on r.deal = f.deal and r.period = f.period

),

running as (

    select
        b.*,
        d.pool_cents,
        b.period - d.first_period + d.first_months as age,
        coalesce({{ last_given('b.cum_net_loss_cents', 'b.deal', 'b.period') }}, 0) as net_loss_to_date_cents
    from both_sources as b
    inner join {{ ref('stg_deals') }} as d on b.deal = d.deal

),

monthly as (

    select
        *,
        -- The month's net loss is the change in the running total, so the months always add up to what was reported.
        net_loss_to_date_cents - lag(net_loss_to_date_cents, 1, cast(0 as bigint)) over (partition by deal order by period) as net_loss_month_cents
    from running
    where age >= 0

)

select
    m.deal,
    m.period,
    m.age,
    m.filed,
    m.accession,
    m.pool_end_cents,
    m.open_loans,
    m.balance_cents,
    m.late_60_cents,
    m.interest_cents,
    m.principal_cents,
    coalesce(m.sold_first_cents, 0) as sold_first_cents,
    coalesce(m.charged_off_cents, 0) as charged_off_cents,
    coalesce(m.charged_off_cents, 0) - m.net_loss_month_cents as recovered_cents,
    m.net_loss_month_cents as net_loss_cents,
    m.net_loss_to_date_cents,
    {{ whole_div('c.share_e7 * m.pool_cents + 5000000', 10000000) }} as planned_to_date_cents
from monthly as m
left join {{ ref('stg_forecast_curves') }} as c on m.deal = c.deal and m.age = c.age
