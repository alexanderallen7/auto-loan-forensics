-- Every loan is in exactly one row, and every row holds at least 30 of them.
select
    g.deal,
    d.lender,
    d.credit_group,
    d.sale_year as year_sold,
    cast(b.shown_rate_band as int) as rate_band,
    cast(b.shown_score_band as int) as score_band,
    {{ total('g.loans') }} as loans,
    {{ dollars(total('g.opening_cents')) }} as opening_balance,
    {{ dollars(total('g.rate_total')) }} / 1000000 as year_of_interest,
    {{ total('g.charged_off_loans') }} as charged_off_loans,
    {{ dollars(total('g.charged_off_cents')) }} as charged_off,
    {{ dollars(total('g.recovered_cents')) }} as recovered,
    {{ dollars(total('g.interest_cents')) }} as interest
from {{ ref('int_deal_groups') }} as g
inner join {{ ref('int_deal_group_bands') }} as b on g.deal = b.deal and g.rate_band = b.rate_band and g.score_band = b.score_band
inner join {{ ref('int_deals') }} as d on g.deal = d.deal
group by g.deal, d.lender, d.credit_group, d.sale_year, b.shown_rate_band, b.shown_score_band
