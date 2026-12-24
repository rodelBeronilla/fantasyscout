{#
  Player x game: how opponents shot with this player the nearest defender, next to what those
  shooters usually make. NBA only. The source reports by game date; a player plays at most one
  game a day, so the game and the team come from the player's box score on that date (the source's
  own team is the player's team when it was fetched).

  The nearest defender is not always the one guarding the shooter (fct_player_game_matchup), and
  one game is a handful of shots. A shot with no defender recorded is in nobody's row. A player
  who defended no shot has no row, and neither does a date that was not collected.
#}

with box as (

    select b.league, b.season, b.game_id, g.game_date, b.player_id, b.team_id
    from {{ ref('player_game_box') }} as b
    inner join {{ ref('games') }} as g
        on g.league = b.league and g.game_id = b.game_id
    where {{ known_before('g.game_date') }}

)

select
    {{ sk(['d.league', 'b.game_id', 'd.player_id']) }} as player_game_sk,
    p.player_sk,
    {{ sk(['d.league', 'b.game_id']) }} as game_sk,
    {{ sk(['d.league', 'b.season', 'b.team_id']) }} as team_sk,
    d.league,
    b.season,
    b.game_id,
    d.game_date,
    b.team_id,
    d.player_id,
    d.defended_field_goals_made,
    d.defended_field_goals_attempted,
    d.defended_field_goal_pct,
    d.defended_field_goal_normal_pct,
    d.defended_three_pointers_made,
    d.defended_three_pointers_attempted,
    d.defended_three_pointer_pct,
    d.defended_three_pointer_normal_pct,
    d.defended_rim_field_goals_made,
    d.defended_rim_field_goals_attempted,
    d.defended_rim_field_goal_pct,
    d.defended_rim_field_goal_normal_pct,
    d._ingest_date
from {{ ref('player_day_shot_defense') }} as d
inner join box as b
    on b.league = d.league and b.game_date = d.game_date and b.player_id = d.player_id
left join {{ ref('dim_player') }} as p
    on p.league = d.league and p.stats_player_id = d.player_id
    and d.game_date >= p.valid_from and (p.valid_to is null or d.game_date <= p.valid_to)
