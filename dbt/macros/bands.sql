{# The position of a value among the lower edges of its bands, counted from zero. Minus one means the file does not say. #}
{% macro band(value, floors) -%}
case when {{ value }} is null then -1
{%- for floor in floors[1:] %} when {{ value }} < {{ floor }} then {{ loop.index0 }}{% endfor %} else {{ floors | length - 1 }} end
{%- endmacro %}

{# One row per band with its name. `kind` is "rate" or "score". #}
{% macro band_rows(floors, kind) -%}
{%- set show = [] -%}
{%- for floor in floors -%}{%- do show.append((floor // 10000) | string ~ '%' if kind == 'rate' else floor | string) -%}{%- endfor -%}
{%- for floor in floors %}
{%- if loop.first -%}{%- set name = 'under ' ~ show[1] -%}
{%- elif loop.last -%}{%- set name = show[-1] ~ ' and up' -%}
{%- else -%}{%- set name = show[loop.index0] ~ ' to ' ~ (show[loop.index] if kind == 'rate' else (floors[loop.index] - 1) | string) -%}{%- endif %}
select {{ loop.index0 }} as band, '{{ name }}' as name, {{ floor }} as starts_at, {{ floors[loop.index] if not loop.last else 'null' }} as ends_before
union all
{%- endfor %}
select -1, '{{ "No rate" if kind == "rate" else "No score" }}', null, null
union all
select {{ mixed() }}, '{{ "Other rates" if kind == "rate" else "Other scores" }}', null, null
{%- endmacro %}

{# The band small groups are added up into, so that no group under 30 loans is shown. #}
{% macro mixed() -%} 99 {%- endmacro %}
