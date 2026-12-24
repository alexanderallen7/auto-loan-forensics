-- Each deal with the average score of its borrowers and the kind of pool that makes it.
with scored as (

    select
        d.*,
        l.loans,
        l.opening_cents,
        l.score_total / nullif(cast(l.score_cents as double), 0) as average_score,
        l.rate_total / nullif(cast(l.rate_cents as double), 0) / 1000000 as average_rate,
        l.term_total / nullif(cast(l.term_cents as double), 0) as average_term,
        l.used_cents / nullif(cast(l.used_known_cents as double), 0) as used_share,
        l.subsidized_cents / nullif(cast(l.subsidized_known_cents as double), 0) as subsidized_share
    from {{ ref('stg_deals') }} as d
    inner join {{ ref('int_deal_loans') }} as l on d.deal = l.deal

)

select
    *,
    case
        when average_score < {{ var('subprime_below') }} then 'Subprime'
        when average_score < {{ var('prime_from') }} then 'Near-prime'
        when average_score is not null then 'Prime'
        else 'No scores'
    end as credit_group
from scored
