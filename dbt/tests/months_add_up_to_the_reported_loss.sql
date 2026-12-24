select d.deal, d.net_loss, m.net_loss as months
from {{ ref('dim_deal') }} as d
inner join (select deal, sum(net_loss) as net_loss from {{ ref('fct_deal_month') }} group by deal) as m on d.deal = m.deal
where abs(m.net_loss - d.net_loss) > 0.01
