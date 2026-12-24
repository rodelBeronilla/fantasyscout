{#
  Player x game x stint: when each player was on the floor, with their points and the score's
  movement in it. NBA only. A game whose rotation has not been collected has no rows.
#}

select
    {{ sk(['s.league', 's.game_id', 's.player_id', 'cast(s.stint_number as string)']) }} as player_game_stint_sk,
    {{ sk(['s.league', 's.game_id', 's.player_id']) }} as player_game_sk,
    p.player_sk,
    {{ sk(['s.league', 's.game_id']) }} as game_sk,
    {{ sk(['s.league', 's.season', 's.team_id']) }} as team_sk,
    s.league,
    s.season,
    s.game_id,
    g.game_date,
    s.team_id,
    s.player_id,
    s.stint_number,
    s.start_minute,
    s.end_minute,
    s.minutes,
    s.points,
    s.plus_minus,
    s._ingest_date
from {{ ref('player_game_stint') }} as s
inner join {{ ref('games') }} as g
    on g.league = s.league and g.game_id = s.game_id
left join {{ ref('dim_player') }} as p
    on p.league = s.league and p.stats_player_id = s.player_id
    and g.game_date >= p.valid_from and (p.valid_to is null or g.game_date <= p.valid_to)
where {{ known_before('g.game_date') }}
