{# The few things DuckDB and Databricks spell differently. #}

{% macro whole_div(a, b) -%} {{ return(adapter.dispatch('whole_div')(a, b)) }} {%- endmacro %}
{% macro default__whole_div(a, b) -%} (({{ a }}) // ({{ b }})) {%- endmacro %}
{% macro databricks__whole_div(a, b) -%} (({{ a }}) div ({{ b }})) {%- endmacro %}

{# The last value that was given, this row included. #}
{% macro last_given(value, by, order) -%} {{ return(adapter.dispatch('last_given')(value, by, order)) }} {%- endmacro %}
{% macro default__last_given(value, by, order) -%} last_value({{ value }} ignore nulls) over (partition by {{ by }} order by {{ order }} rows between unbounded preceding and current row) {%- endmacro %}
{% macro databricks__last_given(value, by, order) -%} last_value({{ value }}) ignore nulls over (partition by {{ by }} order by {{ order }} rows between unbounded preceding and current row) {%- endmacro %}

{# Every day from one date to another, both included. #}
{% macro days(first, last) -%} {{ return(adapter.dispatch('days')(first, last)) }} {%- endmacro %}
{% macro default__days(first, last) -%} select cast(unnest(generate_series({{ first }}, {{ last }}, interval 1 day)) as date) as day {%- endmacro %}
{% macro databricks__days(first, last) -%} select explode(sequence({{ first }}, {{ last }}, interval 1 day)) as day {%- endmacro %}

{# Months are stored as year * 12 + month - 1. #}
{% macro month_end(period) -%} last_day(make_date(cast({{ whole_div(period, 12) }} as int), cast({{ period }} % 12 + 1 as int), 1)) {%- endmacro %}

{# A whole number times a rate in millionths, rounded to the nearest whole number. #}
{% macro times_e6(amount, rate_e6) -%} {{ whole_div(amount ~ ' * ' ~ rate_e6 ~ ' + case when ' ~ amount ~ ' < 0 then -500000 else 500000 end', 1000000) }} {%- endmacro %}

{# Whole numbers added up. DuckDB would widen the total past what other tools can read. #}
{% macro total(value) -%} cast(sum({{ value }}) as bigint) {%- endmacro %}

{# Cents as dollars. #}
{% macro dollars(cents) -%} cast({{ cents }} as double) / 100 {%- endmacro %}
