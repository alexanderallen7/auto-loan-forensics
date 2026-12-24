-- Each deal's loans added up. Averages are weighted by what was still owed at the cutoff.
select
    deal,
    count(*) as loans,
    {{ total('opening_cents') }} as opening_cents,
    {{ total('case when rate_e6 is not null then opening_cents * rate_e6 end') }} as rate_total,
    {{ total('case when rate_e6 is not null then opening_cents end') }} as rate_cents,
    {{ total('score * opening_cents') }} as score_total,
    {{ total('case when score is not null then opening_cents end') }} as score_cents,
    {{ total('case when term > 0 then term * opening_cents end') }} as term_total,
    {{ total('case when term > 0 then opening_cents end') }} as term_cents,
    {{ total('case when used = 1 then opening_cents else 0 end') }} as used_cents,
    {{ total('case when used >= 0 then opening_cents else 0 end') }} as used_known_cents,
    {{ total('case when subsidized = 1 then opening_cents else 0 end') }} as subsidized_cents,
    {{ total('case when subsidized >= 0 then opening_cents else 0 end') }} as subsidized_known_cents,
    {{ total('is_charged_off') }} as charged_off_loans,
    {{ total("case when ending = 'paid off' then 1 else 0 end") }} as paid_off_loans,
    {{ total("case when ending = 'open' then 1 else 0 end") }} as open_loans,
    {{ total('charged_off_cents') }} as charged_off_cents,
    {{ total('recovered_cents') }} as recovered_cents,
    {{ total('interest_cents') }} as interest_cents
from {{ ref('stg_loans') }}
group by deal
