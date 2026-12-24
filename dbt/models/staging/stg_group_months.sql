select
    deal,
    cast(month as int) as month,
    cast(rate_band as int) as rate_band,
    cast(score_band as int) as score_band,
    cast(subsidized as int) as subsidized,
    loans,
    balance_cents,
    late_60_cents,
    interest_cents,
    principal_cents,
    recovered_cents,
    bought_back_cents,
    charged_off_cents,
    charged_off_loans,
    promised_cents
from {{ source('raw', 'group_months') }}
