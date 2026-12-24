{#
  One row per player with the ball, per opponent who guarded them, per game, typed, from the
  league's matchup feed. A game's matchups all come from its newest landing. The feed fills
  neither switches, nor help defense, nor potential assists: they are 0 in every row, so they
  stay in bronze.
#}

select
    league,
    season,
    game_id,
    team_id,
    person_id as player_id,
    case when team_id = home_team_id then away_team_id else home_team_id end as defender_team_id,
    matchup_person_id as defender_player_id,
    league || ':' || game_id || ':' || person_id || ':' || matchup_person_id as player_game_matchup_key,
    try_cast(matchup_minutes_sort as double) / 60.0 as matchup_minutes,
    try_cast(partial_possessions as double) as partial_possessions,
    try_cast(percentage_offensive_total_time as double) as matchup_minutes_pct,
    try_cast(percentage_defender_total_time as double) as defender_matchup_minutes_pct,
    try_cast(percentage_total_time_both_on as double) as shared_time_pct,
    try_cast(player_points as integer) as points,
    try_cast(team_points as integer) as team_points,
    try_cast(matchup_field_goals_made as integer) as field_goals_made,
    try_cast(matchup_field_goals_attempted as integer) as field_goals_attempted,
    try_cast(matchup_three_pointers_made as integer) as three_pointers_made,
    try_cast(matchup_three_pointers_attempted as integer) as three_pointers_attempted,
    try_cast(matchup_free_throws_made as integer) as free_throws_made,
    try_cast(matchup_free_throws_attempted as integer) as free_throws_attempted,
    try_cast(matchup_assists as integer) as assists,
    try_cast(matchup_turnovers as integer) as turnovers,
    try_cast(matchup_blocks as integer) as defender_blocks,
    try_cast(shooting_fouls as integer) as defender_shooting_fouls,
    _ingest_date,
    _source_file
from ({{ latest_snapshot(ref('stats_boxscorematchupsv3')) }}) as newest_stats_boxscorematchupsv3
where game_id is not null and person_id is not null and matchup_person_id is not null
