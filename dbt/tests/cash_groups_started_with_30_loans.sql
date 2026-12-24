select lender, credit_group, year_sold, rate_band, score_band
from {{ ref('fct_group_cash') }}
group by lender, credit_group, year_sold, rate_band, score_band
having sum(loans) < {{ var('smallest_group') }}
