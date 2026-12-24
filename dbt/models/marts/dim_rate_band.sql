select
    cast(band as int) as rate_band,
    name as rate_band_name,
    cast(row_number() over (order by case when band < 0 then 1000 + band when band = {{ mixed() }} then 1000 else band end) as int) as sort_order,
    cast(starts_at as double) / 1000000 as rate_from,
    cast(ends_before as double) / 1000000 as rate_below
from ({{ band_rows(var('rate_floors'), 'rate') }}) as bands
