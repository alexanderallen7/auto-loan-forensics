select lender, credit_group, year_sold
from {{ ref('fct_lender_cash') }}
group by lender, credit_group, year_sold
having sum(loans) < {{ var('smallest_group') }}
