{#
  Puts loan groups too small to show into larger ones, and drops nothing.

  `cells` has one row per group: the columns in `by`, rate_band, score_band and loans. Within a rate band, score bands
  with too few loans go together as "Other scores". If those are still too few, the smallest score band left joins them.
  A rate band with too few loans altogether goes into "Other rates", and the smallest rate band joins it when it has to.
  A rate band's totals change only when the whole band was too small to show.
#}
{% macro shown_bands(cells, by) -%}
{%- set least = var('smallest_group') -%}
{%- set keys = by | join(', ') -%}
with counted as (

    select
        {{ keys }}, rate_band, score_band, loans,
        sum(loans) over (partition by {{ keys }}, rate_band) as band_loans,
        sum(case when loans < {{ least }} then loans else 0 end) over (partition by {{ keys }}, rate_band) as small_loans,
        row_number() over (partition by {{ keys }}, rate_band order by case when loans >= {{ least }} then 0 else 1 end, loans, score_band) as place
    from {{ cells }}

),

rates as (

    select
        {{ keys }}, rate_band, band_loans,
        sum(case when band_loans < {{ least }} then band_loans else 0 end) over (partition by {{ keys }}) as small_loans,
        row_number() over (partition by {{ keys }} order by case when band_loans >= {{ least }} then 0 else 1 end, band_loans, rate_band) as place
    from (select distinct {{ keys }}, rate_band, band_loans from counted) as every_band

),

whole_bands as (

    select
        {{ keys }}, rate_band,
        band_loans < {{ least }} or (small_loans between 1 and {{ least - 1 }} and place = 1) as goes_together
    from rates

)

select
    {% for key in by %}c.{{ key }}, {% endfor %}c.rate_band, c.score_band,
    case when w.goes_together then {{ mixed() }} else c.rate_band end as shown_rate_band,
    case
        when w.goes_together or c.loans < {{ least }} or (c.small_loans between 1 and {{ least - 1 }} and c.place = 1) then {{ mixed() }}
        else c.score_band
    end as shown_score_band
from counted as c
inner join whole_bands as w on {% for key in by %}c.{{ key }} = w.{{ key }} and {% endfor %}c.rate_band = w.rate_band
{%- endmacro %}

{# What small groups from more than one lender, kind of pool and year are called once they are put together. #}
{% macro several() -%}
{{ return({'lender': 'several', 'lender_name': 'Several lenders', 'credit_group': 'Several kinds', 'sale_year': 0}) }}
{%- endmacro %}

{# The cash of a group of loans in one month since the cutoff. The flows come in ten-thousandths of a cent. #}
{% macro cash_columns(f) -%}
    {{ total(f ~ '.loans') }} as loans,
    {{ dollars(total(f ~ '.money_out_cents')) }} as money_out,
    {{ dollars(total(f ~ '.promised_cents')) }} as year_of_interest,
    {{ dollars(total(f ~ '.treasury_total')) }} / 1000000 as year_of_treasury,
    {{ total(f ~ '.charged_off_loans') }} as charged_off_loans,
    {{ dollars(total(f ~ '.paid_e4')) }} / 10000 as paid,
    {{ dollars(total(f ~ '.recovered_e4')) }} / 10000 as recovered,
    {{ dollars(total(f ~ '.charged_off_e4')) }} / 10000 as charged_off,
    {{ dollars(total(f ~ '.open_on_time_e4')) }} / 10000 as open_on_time,
    {{ dollars(total(f ~ '.open_late_e4')) }} / 10000 as open_late
{%- endmacro %}
