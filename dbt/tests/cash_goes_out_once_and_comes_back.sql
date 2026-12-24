-- Money goes out in month 0 and nowhere else, and every group that got any out has some coming back.
select lender, credit_group, year_sold, rate_band, score_band
from {{ ref('fct_group_cash') }}
group by lender, credit_group, year_sold, rate_band, score_band
having sum(case when months_since_cutoff > 0 then money_out else 0 end) <> 0 or sum(money_out) <= 0 or sum(paid + open_on_time + open_late) <= 0
