select
    f.deal,
    cast(f.month as int) as month,
    cast(d.first_period + f.month - 1 as int) as period,
    f.open_loans,
    f.balance_cents,
    f.late_60_cents,
    f.interest_cents,
    f.principal_cents,
    f.charged_off_cents,
    f.recovered_cents,
    f.bought_back_cents,
    f.sold_first_cents
from {{ source('raw', 'file_months') }} as f
inner join {{ source('raw', 'deals') }} as d on f.deal = d.deal
