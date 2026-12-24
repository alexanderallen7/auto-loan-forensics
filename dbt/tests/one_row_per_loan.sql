select deal, loan
from {{ ref('stg_loans') }}
group by deal, loan
having count(*) > 1
