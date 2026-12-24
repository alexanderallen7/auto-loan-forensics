select
    deal,
    cast(period as int) as period,
    filed,
    accession,
    charged_off_cents,
    net_loss_cents,
    cum_net_loss_cents,
    pool_end_cents
from {{ source('raw', 'deal_months') }}
