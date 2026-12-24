{#
  One row per player per stint on the floor, typed, from the league's rotation feed. A game's
  stints all come from its newest landing. The feed counts tenths of a second of game time from
  tip-off, overtime included, so 600 of them are a minute. Stints are kept as sent: a player who
  goes out and back in at the same stoppage has two that touch, and a stint can last no time.
#}

select
    league,
    season,
    game_id,
    team_id,
    person_id as player_id,
    league || ':' || game_id || ':' || person_id as player_game_key,
    cast(row_number() over (
        partition by league, game_id, person_id
        order by try_cast(in_time_real as double), try_cast(out_time_real as double)
    ) as integer) as stint_number,
    try_cast(in_time_real as double) / 600.0 as start_minute,
    try_cast(out_time_real as double) / 600.0 as end_minute,
    (try_cast(out_time_real as double) - try_cast(in_time_real as double)) / 600.0 as minutes,
    try_cast(player_pts as integer) as points,
    -- written as "-5.0", like the box score's plus-minus
    cast(try_cast(pt_diff as double) as integer) as plus_minus,
    _ingest_date,
    _source_file
from ({{ latest_snapshot(ref('stats_gamerotation')) }}) as newest_stats_gamerotation
where game_id is not null and person_id is not null
