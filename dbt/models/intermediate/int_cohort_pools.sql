-- Groups with too few loans are put together across lenders and years, inside their own rate band and score band,
-- so that totals by interest rate and credit score stay exact. If what goes together is still too few, the smallest
-- group with the same rate and score joins it.
{%- set least = var('smallest_group') %}
with counted as (

    select
        *,
        sum(case when loans < {{ least }} then loans else 0 end) over (partition by rate_band, score_band) as small_loans,
        row_number() over (
            partition by rate_band, score_band
            order by case when loans >= {{ least }} then 0 else 1 end, loans, lender, credit_group, sale_year
        ) as place
    from {{ ref('int_cohort_groups') }}

),

marked as (

    select
        *,
        loans < {{ least }} or (small_loans between 1 and {{ least - 1 }} and place = 1) as goes_together
    from counted

)

select
    lender,
    credit_group,
    sale_year,
    rate_band,
    score_band,
    loans,
    case when goes_together then '{{ several().lender }}' else lender end as shown_lender,
    case when goes_together then '{{ several().credit_group }}' else credit_group end as shown_credit_group,
    case when goes_together then {{ several().sale_year }} else sale_year end as shown_sale_year
from marked
