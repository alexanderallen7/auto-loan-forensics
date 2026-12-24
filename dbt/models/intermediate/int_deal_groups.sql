-- Each deal's loans by rate band and credit score band, before small groups are put together.
select
    deal,
    rate_band,
    score_band,
    count(*) as loans,
    {{ total('opening_cents') }} as opening_cents,
    {{ total('coalesce(rate_e6, 0) * opening_cents') }} as rate_total,
    {{ total('is_charged_off') }} as charged_off_loans,
    {{ total('charged_off_cents') }} as charged_off_cents,
    {{ total('recovered_cents') }} as recovered_cents,
    {{ total('interest_cents') }} as interest_cents
from {{ ref('stg_loans') }}
group by deal, rate_band, score_band
