with latest as (

    select
        *,
        row_number() over (partition by deal order by period desc) as place
    from {{ ref('int_deal_months') }}

),

sized as (

    select
        *,
        score_total / nullif(cast(score_cents as double), 0) as average_score
    from {{ ref('int_deal_loans') }}

)

select
    d.deal,
    d.deal_name,
    d.lender,
    d.lender_name,
    case when s.average_score < {{ var('subprime_below') }} then 'Subprime' when s.average_score < {{ var('prime_from') }} then 'Near-prime' when s.average_score is not null then 'Prime' else 'No scores' end as credit_group,
    d.sold,
    d.sale_year,
    d.cutoff,
    case when d.ended then 'Ended' else 'Still reporting' end as status,
    case when d.ended or d.age >= {{ var('judge_months') }} then 'Yes' else 'No' end as old_enough_to_judge,
    case when d.reconciles then 'Yes' else 'No' end as matches_its_reports,
    d.age as months_since_cutoff,
    s.loans,
    {{ dollars('d.pool_cents') }} as pool,
    {{ dollars('s.opening_cents') }} as opening_balance,
    s.rate_total / nullif(cast(s.rate_cents as double), 0) / 1000000 as average_rate,
    s.average_score,
    s.term_total / nullif(cast(s.term_cents as double), 0) as average_term,
    s.used_cents / nullif(cast(s.used_known_cents as double), 0) as used_share,
    s.subsidized_cents / nullif(cast(s.subsidized_known_cents as double), 0) as subsidized_share,
    cast(f.life_e6 as double) / 1000000 as published_loss,
    case when f.published then 'Yes' else 'No' end as has_published_loss,
    {{ dollars('l.net_loss_to_date_cents') }} as net_loss,
    l.net_loss_to_date_cents / cast(d.pool_cents as double) as net_loss_share,
    {{ dollars('l.planned_to_date_cents') }} as planned_net_loss,
    f.prospectus
from {{ ref('stg_deals') }} as d
inner join sized as s on d.deal = s.deal
left join latest as l on d.deal = l.deal and l.place = 1
left join {{ ref('stg_forecasts') }} as f on d.deal = f.deal
