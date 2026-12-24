{#
  Player x game: when the player first came on and last went off, against the game's length. Facts
  only: a player who last went off early may have been hurt, fouled out or rested in a decided
  game, and nothing here says which. The game's length is the end of its last stint: five a side
  are on the floor when it ends.
#}

with stints as (

    select
        *,
        max(end_minute) over (partition by league, game_id) as game_minutes
    from {{ ref('fct_player_game_stint') }}

)

select
    {{ sk(['league', 'game_id', 'player_id']) }} as player_game_sk,
    player_sk,
    game_sk,
    team_sk,
    league,
    season,
    game_id,
    game_date,
    team_id,
    player_id,
    cast(count(*) as integer) as stints,
    sum(minutes) as minutes,
    min(start_minute) as first_in_minute,
    max(end_minute) as last_out_minute,
    game_minutes,
    game_minutes - max(end_minute) as minutes_left_after_last_out,
    max(_ingest_date) as _ingest_date
from stints
group by
    player_sk, game_sk, team_sk, league, season, game_id, game_date, team_id, player_id, game_minutes
