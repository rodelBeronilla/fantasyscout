{#
  Player x game: who was on a team's inactive list. NBA only. A player who dressed and did not
  play is not here: the box score lists them, with a note (fct_player_game.comment).
#}

select
    {{ sk(['i.league', 'i.game_id', 'i.player_id']) }} as player_game_sk,
    p.player_sk,
    {{ sk(['i.league', 'i.game_id']) }} as game_sk,
    {{ sk(['i.league', 'i.season', 'i.team_id']) }} as team_sk,
    i.league,
    i.season,
    i.game_id,
    g.game_date,
    i.team_id,
    i.player_id,
    i.player_name,
    i._ingest_date
from {{ ref('player_game_inactive') }} as i
inner join {{ ref('games') }} as g
    on g.league = i.league and g.game_id = i.game_id
left join {{ ref('dim_player') }} as p
    on p.league = i.league and p.stats_player_id = i.player_id
    and g.game_date >= p.valid_from and (p.valid_to is null or g.game_date <= p.valid_to)
where {{ known_before('g.game_date') }}
