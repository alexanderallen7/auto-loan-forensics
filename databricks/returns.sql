-- The yearly return after losses, worked out in SQL for the dashboard: 12 times the monthly rate at which the money that came back
-- is worth what was lent. aggregate() halves the range the rate can lie in 60 times. The study gets the same returns in Python.
create or replace table identifier(:catalog || '.' || :schema || '.returns_after_losses')
comment 'What loans charged, what was kept after losses, and the Treasury yield for the same time, as shares a year. Deals old enough to judge, loans without a subsidized rate.' as
with cash as (
  select 'All loans' as grouped_by, 0 as band, * except (lender, credit_group, year_sold) from identifier(:catalog || '.' || :schema || '.fct_lender_cash')
  union all
  select 'Year sold', year_sold, * except (lender, credit_group, year_sold) from identifier(:catalog || '.' || :schema || '.fct_lender_cash') where year_sold > 0
  union all
  select 'Interest rate', rate_band, * except (lender, credit_group, year_sold, rate_band, score_band) from identifier(:catalog || '.' || :schema || '.fct_group_cash')
  union all
  select 'Credit score', score_band, * except (lender, credit_group, year_sold, rate_band, score_band) from identifier(:catalog || '.' || :schema || '.fct_group_cash')
),
names as (
  select 'All loans' as grouped_by, 0 as band, 'All loans' as name, 1 as sort_order
  union all
  select 'Year sold', year_sold, string(year_sold), year_sold from identifier(:catalog || '.' || :schema || '.dim_year_sold')
  union all
  select 'Interest rate', rate_band, rate_band_name, sort_order from identifier(:catalog || '.' || :schema || '.dim_rate_band') where rate_band not in (-1, 99)
  union all
  select 'Credit score', score_band, score_band_name, sort_order from identifier(:catalog || '.' || :schema || '.dim_score_band') where score_band <> 99
),
months as (
  select grouped_by, band, name, sort_order, months_since_cutoff as month, sum(loans) as loans, sum(charged_off_loans) as charged_off_loans, sum(money_out) as money_out,
         sum(year_of_interest) as interest, sum(year_of_treasury) as treasury, sum(paid) as paid, sum(recovered) as recovered, sum(charged_off) as charged_off,
         sum(open_on_time) as open_on_time, sum(open_late) as open_late
  from cash join names using (grouped_by, band)
  group by all
),
-- A balance that is 60 or more days late at the end counts at the share of charge-offs its own group got back.
rated as (
  select *, coalesce(least(greatest(sum(recovered) over one / nullif(sum(charged_off) over one, 0), 0), 1), 0) as came_back
  from months
  window one as (partition by grouped_by, band)
),
flows as (
  select grouped_by, name, sort_order, sum(loans) as loans, sum(charged_off_loans) as charged_off_loans, sum(money_out) as money_out,
         sum(interest) / sum(money_out) as charged, sum(treasury) / sum(money_out) as treasury,
         collect_list(struct(month, paid + recovered + open_on_time + came_back * open_late as back)) as cash
  from rated
  group by grouped_by, name, sort_order
  having sum(loans) >= 1000
),
solved as (
  select *, 12 * aggregate(sequence(1, 60), struct(-0.9D as low, 1D as high),
                           (rate, step) -> if(aggregate(cash, 0D, (worth, m) -> worth + m.back / pow(1 + (rate.low + rate.high) / 2, m.month)) > money_out,
                                              struct((rate.low + rate.high) / 2 as low, rate.high as high),
                                              struct(rate.low as low, (rate.low + rate.high) / 2 as high)),
                           rate -> (rate.low + rate.high) / 2) as kept
  from flows
)
select grouped_by, name, sort_order, loans, money_out, charged_off_loans / loans as charged_off_share, charged, kept, charged - kept as lost, treasury
from solved;
