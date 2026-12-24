with groups as (

    -- A lender is called by the kind of pool that holds most of its money.
    select
        lender,
        credit_group,
        row_number() over (partition by lender order by sum(pool_cents) desc, credit_group) as place
    from {{ ref('int_deals') }}
    group by lender, credit_group

)

select
    d.lender,
    d.lender_name,
    g.credit_group as main_credit_group,
    count(*) as deals,
    min(d.sold) as first_sale,
    max(d.sold) as last_sale
from {{ ref('int_deals') }} as d
inner join groups as g on d.lender = g.lender and g.place = 1
group by d.lender, d.lender_name, g.credit_group
union all
select '{{ several().lender }}', '{{ several().lender_name }}', '{{ several().credit_group }}', 0, cast(null as date), cast(null as date)
