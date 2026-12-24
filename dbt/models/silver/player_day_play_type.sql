{#
  One row per player, team, play type, side and landing day: season-to-date totals, typed. The
  source has no per-game form, so each landing is a snapshot. It is kept only when it differs from
  the one before, so a day without rows means the totals of the last snapshot still stood, or that
  nothing was collected. is_latest marks each season's newest snapshot of a play type and side.
#}

select
    league,
    season,
    case substr(season_id, 1, 1) when '2' then 'regular-season' when '4' then 'playoffs' end as season_type,
    cast(_ingest_date as date) as observed_date,
    player_id,
    team_id,
    play_type,
    lower(type_grouping) as side,
    concat_ws(':', league, season_id, cast(cast(_ingest_date as date) as string), player_id, team_id, play_type, lower(type_grouping)) as player_day_play_type_key,
    player_name,
    try_cast(percentile as double) as synergy_percentile,
    try_cast(gp as integer) as games_played,
    try_cast(poss as integer) as possessions,
    try_cast(poss_pct as double) as possessions_pct,
    try_cast(pts as integer) as points,
    try_cast(ppp as double) as points_per_possession,
    try_cast(fgm as integer) as field_goals_made,
    try_cast(fga as integer) as field_goals_attempted,
    try_cast(fg_pct as double) as field_goal_pct,
    try_cast(efg_pct as double) as effective_field_goal_pct,
    try_cast(score_poss_pct as double) as scoring_possessions_pct,
    try_cast(ft_poss_pct as double) as free_throw_possessions_pct,
    try_cast(tov_poss_pct as double) as turnover_possessions_pct,
    try_cast(sf_poss_pct as double) as shooting_foul_possessions_pct,
    try_cast(plusone_poss_pct as double) as and_one_possessions_pct,
    _ingest_date = max(_ingest_date) over (partition by league, season, request_key) as is_latest,
    _ingest_date,
    _source_file
from {{ ref('stats_synergyplaytypes') }}
where player_id is not null
    and {{ known_before('cast(_ingest_date as date)') }}
