-- Putting small groups together must not lose or repeat a loan.
select d.deal, d.loans, g.loans as grouped
from {{ ref('dim_deal') }} as d
left join (select deal, sum(loans) as loans from {{ ref('fct_loan_group') }} group by deal) as g on d.deal = g.deal
where g.loans is null or g.loans <> d.loans
