-- One row per deal. Its losses and its age are the last report's. The newest loan file can be a month further on.
with latest as (

    select
        *,
        row_number() over (partition by deal order by period desc) as place
    from {{ ref('int_deal_months') }}
    where filed is not null

)

select
    d.deal,
    d.deal_name,
    d.lender_name,
    d.credit_group,
    d.sold,
    d.sale_year as year_sold,
    d.cutoff,
    case when d.ended then 'Ended' else 'Still reporting' end as status,
    case when d.ended or d.age >= {{ var('judge_months') }} then 'Yes' else 'No' end as old_enough_to_judge,
    case when d.reconciles then 'Yes' else 'No' end as matches_its_reports,
    l.age as months_since_cutoff,
    d.loans,
    {{ dollars('d.pool_cents') }} as pool,
    {{ dollars('d.opening_cents') }} as opening_balance,
    d.average_rate,
    d.average_score,
    d.average_term,
    d.used_share,
    d.subsidized_share,
    cast(f.life_e6 as double) / 1000000 as published_loss,
    case when f.published then 'Yes' else 'No' end as has_published_loss,
    {{ dollars('l.net_loss_to_date_cents') }} as net_loss,
    l.net_loss_to_date_cents / cast(d.pool_cents as double) as net_loss_share,
    {{ dollars('l.planned_to_date_cents') }} as planned_net_loss,
    f.prospectus
from {{ ref('int_deals') }} as d
left join latest as l on d.deal = l.deal and l.place = 1
left join {{ ref('stg_forecasts') }} as f on d.deal = f.deal
