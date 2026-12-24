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

)

select
    day,
    last_day(day) as month_end,
    cast(extract(year from day) as int) as year,
    cast(extract(quarter from day) as int) as quarter,
    cast(extract(month from day) as int) as month,
    cast(extract(year from day) as int) * 12 + cast(extract(month from day) as int) - 1 as period
from every_day
