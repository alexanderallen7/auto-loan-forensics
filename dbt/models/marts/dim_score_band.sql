select
    cast(band as int) as score_band,
    name as score_band_name,
    cast(row_number() over (order by case when band < 0 then 1000 + band when band = {{ mixed() }} then 1000 else band end) as int) as sort_order,
    cast(starts_at as int) as score_from,
    cast(ends_before as int) as score_below
from ({{ band_rows(var('score_floors'), 'score') }}) as bands
