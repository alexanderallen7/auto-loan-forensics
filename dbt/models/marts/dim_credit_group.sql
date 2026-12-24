select 'Subprime' as credit_group, 1 as sort_order, 'Average credit score under {{ var("subprime_below") }}' as what_it_means
union all
select 'Near-prime', 2, 'Average credit score from {{ var("subprime_below") }} to {{ var("prime_from") - 1 }}'
union all
select 'Prime', 3, 'Average credit score of {{ var("prime_from") }} or more'
union all
select 'No scores', 4, 'The lender gives no credit scores'
union all
select '{{ several().credit_group }}', 5, 'Groups with too few loans to show on their own, put together'
