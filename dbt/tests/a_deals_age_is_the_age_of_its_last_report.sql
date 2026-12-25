-- Losses come from the reports, so a deal's age has to be the last report's. Loan files can come out a month before it.
select d.deal, d.months_since_cutoff, m.age
from {{ ref('dim_deal') }} as d
inner join (select deal, max(age) as age from {{ ref('int_deal_months') }} where filed is not null group by deal) as m on d.deal = m.deal
where d.months_since_cutoff <> m.age
