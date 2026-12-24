{% test at_least(model, column_name, smallest) %}
select {{ column_name }}
from {{ model }}
where {{ column_name }} < {{ smallest }}
{% endtest %}
