-- Every day from the start of the first year a deal was sold to the end of the last year with a report.
with years as (

    select
        min(sale_year) as first_year,
        max({{ whole_div('last_period', 12) }}) as last_year
    from {{ ref('stg_deals') }}

),

every_day as (

    {{ days('make_date(cast(first_year as int), 1, 1)', 'make_date(cast(last_year as int), 12, 31)') }}
    from years

),

months as (

    select distinct period
    from {{ ref('int_deal_months') }}

),

newest as (

    select max(period) as period
    from months

),

-- The months each deal should have a report for.
spans as (

    select
        m.deal,
        min(m.period) as first_period,
        case when d.ended then max(m.period) else max(n.period) end as last_period
    from {{ ref('int_deal_months') }} as m
    inner join {{ ref('int_deals') }} as d on m.deal = d.deal
    cross join newest as n
    group by m.deal, d.ended

),

covered as (

    select
        p.period,
        count(*) as open_deals,
        count(m.deal) as with_a_report
    from months as p
    inner join spans as s on p.period between s.first_period and s.last_period
    left join {{ ref('int_deal_months') }} as m on s.deal = m.deal and p.period = m.period
    group by p.period

)

select
    e.day,
    last_day(e.day) as month_end,
    cast(extract(year from e.day) as int) as year,
    cast(extract(quarter from e.day) as int) as quarter,
    cast(extract(month from e.day) as int) as month,
    cast(extract(year from e.day) as int) * 12 + cast(extract(month from e.day) as int) - 1 as period,
    -- Lenders file on different days, so the newest month is missing some of them for a few weeks.
    case when c.with_a_report * 100 >= c.open_deals * {{ var('month_is_complete_at') }} then 'Yes' else 'No' end as most_deals_reported
from every_day as e
left join covered as c
    on cast(extract(year from e.day) as int) * 12 + cast(extract(month from e.day) as int) - 1 = c.period
