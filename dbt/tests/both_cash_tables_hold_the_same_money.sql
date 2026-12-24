-- The two tables are the same cash cut two ways, so every month adds up to the same loans and money by rate and score or without.
with by_group as (

    select months_since_cutoff, sum(loans) as loans, sum(money_out) as money_out, sum(paid) as paid, sum(recovered) as recovered
    from {{ ref('fct_group_cash') }}
    group by months_since_cutoff

),

by_lender as (

    select months_since_cutoff, sum(loans) as loans, sum(money_out) as money_out, sum(paid) as paid, sum(recovered) as recovered
    from {{ ref('fct_lender_cash') }}
    group by months_since_cutoff

)

select g.months_since_cutoff
from by_group as g
full outer join by_lender as l on g.months_since_cutoff = l.months_since_cutoff
where
    g.months_since_cutoff is null or l.months_since_cutoff is null or g.loans <> l.loans
    or abs(g.money_out - l.money_out) > 1 or abs(g.paid - l.paid) > 1 or abs(g.recovered - l.recovered) > 1
