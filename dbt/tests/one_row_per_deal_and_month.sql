select deal, month_end
from {{ ref('fct_deal_month') }}
group by deal, month_end
having count(*) > 1
