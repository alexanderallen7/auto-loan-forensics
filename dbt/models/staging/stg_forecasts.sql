select
    deal,
    filed as prospectus_filed,
    keeps,
    published,
    life_e6,
    to_call_e6,
    timing,
    link as prospectus
from {{ source('raw', 'forecasts') }}
