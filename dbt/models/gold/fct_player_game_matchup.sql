{#
  Player x game x defender: who guarded each player, for how long, and what the player and their
  team scored meanwhile. Read by player_id for who guarded a player, by defender_player_id for
  whom a player guarded. NBA only. A game whose matchups have not been collected has no rows.

  What it does not say:

  - Matchup minutes are not minutes on the floor. The source times only the part of a possession
    in which it has a defender on the player, so in three sampled games a player's matchups came
    to 38% of the box score's minutes.
  - One possession can count in several rows: when the defender changes, each gets the part they
    had (partial possessions). The source does not say which changes were switches.
  - A shot counts against the defender the source has on the player, who need not be the one
    nearest the shot: that is fct_player_game_shot_defense, and the two differ for most players.
  - Points fall a little short of the box score's: some free throws and a few shots have no
    defender. Turnovers fall further short, and assists can come to one more or less.
#}

select
    {{ sk(['m.league', 'm.game_id', 'm.player_id', 'm.defender_player_id']) }} as player_game_matchup_sk,
    {{ sk(['m.league', 'm.game_id', 'm.player_id']) }} as player_game_sk,
    {{ sk(['m.league', 'm.game_id', 'm.defender_player_id']) }} as defender_player_game_sk,
    p.player_sk,
    d.player_sk as defender_player_sk,
    {{ sk(['m.league', 'm.game_id']) }} as game_sk,
    {{ sk(['m.league', 'm.season', 'm.team_id']) }} as team_sk,
    {{ sk(['m.league', 'm.season', 'm.defender_team_id']) }} as defender_team_sk,
    m.league,
    m.season,
    m.game_id,
    g.game_date,
    m.team_id,
    m.player_id,
    m.defender_team_id,
    m.defender_player_id,
    m.matchup_minutes,
    m.partial_possessions,
    m.matchup_minutes_pct,
    m.defender_matchup_minutes_pct,
    m.shared_time_pct,
    m.points,
    m.team_points,
    m.field_goals_made,
    m.field_goals_attempted,
    m.three_pointers_made,
    m.three_pointers_attempted,
    m.free_throws_made,
    m.free_throws_attempted,
    m.assists,
    m.turnovers,
    m.defender_blocks,
    m.defender_shooting_fouls,
    m._ingest_date
from {{ ref('player_game_matchup') }} as m
inner join {{ ref('games') }} as g
    on g.league = m.league and g.game_id = m.game_id
left join {{ ref('dim_player') }} as p
    on p.league = m.league and p.stats_player_id = m.player_id
    and g.game_date >= p.valid_from and (p.valid_to is null or g.game_date <= p.valid_to)
left join {{ ref('dim_player') }} as d
    on d.league = m.league and d.stats_player_id = m.defender_player_id
    and g.game_date >= d.valid_from and (d.valid_to is null or g.game_date <= d.valid_to)
where {{ known_before('g.game_date') }}
