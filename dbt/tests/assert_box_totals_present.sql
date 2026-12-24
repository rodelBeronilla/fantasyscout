{{ config(severity='error', tags=['quality', 'closure']) }}

-- Every counting stat of a team row is there. A null compares as neither equal nor different, so
-- assert_box_closure cannot see it, and that check lets a few differences through; a source that
-- dropped or renamed a column must block (#383). The player rows' nulls are assert_box_arithmetic's.
{% set stats = [
    'points', 'field_goals_made', 'field_goals_attempted', 'three_pointers_made',
    'three_pointers_attempted', 'free_throws_made', 'free_throws_attempted', 'rebounds_offensive',
    'rebounds_defensive', 'rebounds_total', 'assists', 'steals', 'blocks', 'turnovers',
    'fouls_personal',
] %}
select
    team_game_key,
    league,
    game_id,
    game_date,
    team_abbreviation
from {{ ref('fct_team_game') }}
where
    {%- for stat in stats %}
    {{ 'or ' if not loop.first }}{{ stat }} is null
    {%- endfor %}
