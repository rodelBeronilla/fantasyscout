{#
  One row per NBA player per game date: the opponents' shots with this player the nearest
  defender, all of them, the threes, and those from inside six feet. The source has no per-game
  form, so each set is landed one game date at a time (request keys like rim-2026-12-22), and a
  date's rows all come from its newest landing. The source leaves a player out of a set in which
  they defended no shot: that is 0 when the date's set was collected and null when it was not. A
  player who defended no shot at all has no row.
#}

{% set sets = {
    'overall': ('d_fgm', 'd_fga', 'd_fg_pct', 'normal_fg_pct'),
    'three': ('fg3m', 'fg3a', 'fg3_pct', 'ns_fg3_pct'),
    'rim': ('fgm_lt_06', 'fga_lt_06', 'lt_06_pct', 'ns_lt_06_pct'),
} %}
{% set shots = {
    'overall': ('defended_field_goals', 'defended_field_goal'),
    'three': ('defended_three_pointers', 'defended_three_pointer'),
    'rim': ('defended_rim_field_goals', 'defended_rim_field_goal'),
} %}

with {% for name, columns in sets.items() %}{{ name }} as (

    select
        league,
        season,
        right(request_key, 10) as game_day,
        close_def_person_id as player_id,
        try_cast(try_cast({{ columns[0] }} as double) as integer) as made,
        try_cast(try_cast({{ columns[1] }} as double) as integer) as attempted,
        try_cast({{ columns[2] }} as double) as pct,
        try_cast({{ columns[3] }} as double) as normal_pct,
        _ingest_date
    from ({{ latest_snapshot(ref('stats_leaguedashptdefend_' ~ name)) }}) as newest_{{ name }}
    where close_def_person_id is not null

),

{{ name }}_days as (

    select distinct league, game_day from {{ name }}

),

{% endfor %}player_days as (

    select league, season, game_day, player_id from overall
    union
    select league, season, game_day, player_id from three
    union
    select league, season, game_day, player_id from rim

)

select
    d.league,
    d.season,
    cast(d.game_day as date) as game_date,
    d.player_id,
    d.league || ':' || d.game_day || ':' || d.player_id as player_day_key,
    {% for name, (goals, goal) in shots.items() %}
    case when {{ name }}_days.game_day is not null then coalesce({{ name }}.made, 0) end as {{ goals }}_made,
    case when {{ name }}_days.game_day is not null then coalesce({{ name }}.attempted, 0) end as {{ goals }}_attempted,
    {{ name }}.pct as {{ goal }}_pct,
    {{ name }}.normal_pct as {{ goal }}_normal_pct,
    {% endfor %}
    greatest(overall._ingest_date, three._ingest_date, rim._ingest_date) as _ingest_date
from player_days as d
{% for name in sets %}
left join {{ name }}
    on {{ name }}.league = d.league and {{ name }}.game_day = d.game_day and {{ name }}.player_id = d.player_id
left join {{ name }}_days
    on {{ name }}_days.league = d.league and {{ name }}_days.game_day = d.game_day
{% endfor %}
