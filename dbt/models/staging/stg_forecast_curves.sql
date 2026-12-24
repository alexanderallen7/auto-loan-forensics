select
    deal,
    cast(month as int) as age,
    share_e7
from {{ source('raw', 'forecast_curves') }}
