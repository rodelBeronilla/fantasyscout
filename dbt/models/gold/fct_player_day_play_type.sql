{#
  Player x team x day x play type x side: how a player's possessions started and ended, as
  season-to-date totals on each day collected; is_latest marks each season's newest. NBA only,
  regular season and playoffs apart. A traded player has a row with each team, never a total. The
  source leaves out a player with fewer than ten possessions of a play type, and sends at most 400
  rows of one, so no row does not mean none (warn_play_type_row_limit).
#}

with last_game as (

    -- the player's stint with the team that season: the one their last game for it fell in
    select league, season, player_id, team_id, player_sk
    from {{ ref('fct_player_game') }}
    qualify row_number() over (
        partition by league, season, player_id, team_id order by game_date desc, game_id desc
    ) = 1

)

select
    {{ sk(['s.league', 's.season', 's.season_type', 'cast(s.observed_date as string)', 's.player_id', 's.team_id', 's.play_type', 's.side']) }} as player_day_play_type_sk,
    g.player_sk,
    t.team_sk,
    s.league,
    s.season,
    s.season_type,
    s.observed_date,
    s.player_id,
    s.team_id,
    s.play_type,
    s.side,
    s.player_name,
    s.synergy_percentile,
    s.games_played,
    s.possessions,
    s.possessions_pct,
    s.points,
    s.points_per_possession,
    s.field_goals_made,
    s.field_goals_attempted,
    s.field_goal_pct,
    s.effective_field_goal_pct,
    s.scoring_possessions_pct,
    s.free_throw_possessions_pct,
    s.turnover_possessions_pct,
    s.shooting_foul_possessions_pct,
    s.and_one_possessions_pct,
    s.is_latest,
    s._ingest_date
from {{ ref('player_day_play_type') }} as s
left join last_game as g
    on g.league = s.league and g.season = s.season and g.player_id = s.player_id and g.team_id = s.team_id
left join {{ ref('dim_team') }} as t
    on t.league = s.league and t.season = s.season and t.team_id = s.team_id
