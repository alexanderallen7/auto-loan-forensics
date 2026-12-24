-- One row per loan, with its bands.
with loans as (

    select
        *,
        case when score between {{ var('score_low') }} and {{ var('score_high') }} then score end as known_score
    from {{ source('raw', 'loans') }}

)

select
    deal,
    loan,
    opening_balance as opening_cents,
    rate as rate_e6,
    known_score as score,
    term,
    amount as amount_cents,
    vehicle_value as vehicle_cents,
    {{ band('rate', var('rate_floors')) }} as rate_band,
    {{ band('known_score', var('score_floors')) }} as score_band,
    case new_used when 1 then 0 when 2 then 1 else -1 end as used,
    -- Subsidy codes are bits: 1 is "no subsidy" and 128 is "not available".
    case when coalesce(subvented, 0) in (0, 128) then -1 when subvented = 1 then 0 else 1 end as subsidized,
    case ending when 0 then 'open' when 1 then 'charged off' when 2 then 'paid off' when 3 then 'taken back' else 'not explained' end as ending,
    case when ending = 1 then 1 else 0 end as is_charged_off,
    end_month,
    total_interest as interest_cents,
    total_principal as principal_cents,
    total_chargeoff as charged_off_cents,
    total_recovery as recovered_cents
from loans
