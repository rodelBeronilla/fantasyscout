{{ config(partition_by=(['league', 'season'] if target.type == 'databricks' else none)) }}

{# Raw stats `boxscorematchupsv3` payloads parsed to rows: each player with the ball, and under them each defender who guarded them; values stay text until silver. The outer player is the one on offense: their points and shots in the rows add up to their own box score. #}

with files as (

    select *, {{ sha256('landed.payload') }} as _payload_hash
    from ({{ landing_files('stats', 'boxscorematchupsv3') }}) as landed
    {{ bronze_incremental_filter() }}

),

{# The payload is not carried past the players: a game has some two hundred rows. #}
players as (

    {% for side in ('home', 'away') %}
    select
        files._source_file,
        files.league,
        files.season,
        files._ingest_date,
        files.request_key,
        files._payload_hash,
        {{ json_text('files.payload', '$.boxScoreMatchups.gameId') }} as game_id,
        {{ json_text('files.payload', '$.boxScoreMatchups.homeTeamId') }} as home_team_id,
        {{ json_text('files.payload', '$.boxScoreMatchups.awayTeamId') }} as away_team_id,
        '{{ side }}' as side,
        {{ json_text('files.payload', '$.boxScoreMatchups.' ~ side ~ 'Team.teamId') }} as team_id,
        {{ json_rows('files.payload', '$.boxScoreMatchups.' ~ side ~ 'Team.players') }} as player
    from files
    {% if not loop.last %}union all{% endif %}
    {% endfor %}

),

matchups as (

    select
        players.*,
        {{ json_rows('players.player', '$.matchups') }} as matchup
    from players

)

select
    matchups._source_file,
    matchups.league,
    matchups.season,
    matchups._ingest_date,
    matchups.request_key,
    matchups._payload_hash,
    matchups.game_id,
    matchups.home_team_id,
    matchups.away_team_id,
    matchups.side,
    matchups.team_id,
    {{ json_text('matchups.player', '$.personId') }} as person_id,
    {{ json_text('matchups.player', '$.nameI') }} as name_i,
    {{ json_text('matchups.matchup', '$.personId') }} as matchup_person_id,
    {{ json_text('matchups.matchup', '$.nameI') }} as matchup_name_i,
    {{ json_text('matchups.matchup', '$.statistics.matchupMinutes') }} as matchup_minutes,
    {{ json_text('matchups.matchup', '$.statistics.matchupMinutesSort') }} as matchup_minutes_sort,
    {{ json_text('matchups.matchup', '$.statistics.partialPossessions') }} as partial_possessions,
    {{ json_text('matchups.matchup', '$.statistics.percentageDefenderTotalTime') }} as percentage_defender_total_time,
    {{ json_text('matchups.matchup', '$.statistics.percentageOffensiveTotalTime') }} as percentage_offensive_total_time,
    {{ json_text('matchups.matchup', '$.statistics.percentageTotalTimeBothOn') }} as percentage_total_time_both_on,
    {{ json_text('matchups.matchup', '$.statistics.switchesOn') }} as switches_on,
    {{ json_text('matchups.matchup', '$.statistics.playerPoints') }} as player_points,
    {{ json_text('matchups.matchup', '$.statistics.teamPoints') }} as team_points,
    {{ json_text('matchups.matchup', '$.statistics.matchupAssists') }} as matchup_assists,
    {{ json_text('matchups.matchup', '$.statistics.matchupPotentialAssists') }} as matchup_potential_assists,
    {{ json_text('matchups.matchup', '$.statistics.matchupTurnovers') }} as matchup_turnovers,
    {{ json_text('matchups.matchup', '$.statistics.matchupBlocks') }} as matchup_blocks,
    {{ json_text('matchups.matchup', '$.statistics.matchupFieldGoalsMade') }} as matchup_field_goals_made,
    {{ json_text('matchups.matchup', '$.statistics.matchupFieldGoalsAttempted') }} as matchup_field_goals_attempted,
    {{ json_text('matchups.matchup', '$.statistics.matchupFieldGoalsPercentage') }} as matchup_field_goals_percentage,
    {{ json_text('matchups.matchup', '$.statistics.matchupThreePointersMade') }} as matchup_three_pointers_made,
    {{ json_text('matchups.matchup', '$.statistics.matchupThreePointersAttempted') }} as matchup_three_pointers_attempted,
    {{ json_text('matchups.matchup', '$.statistics.matchupThreePointersPercentage') }} as matchup_three_pointers_percentage,
    {{ json_text('matchups.matchup', '$.statistics.helpBlocks') }} as help_blocks,
    {{ json_text('matchups.matchup', '$.statistics.helpFieldGoalsMade') }} as help_field_goals_made,
    {{ json_text('matchups.matchup', '$.statistics.helpFieldGoalsAttempted') }} as help_field_goals_attempted,
    {{ json_text('matchups.matchup', '$.statistics.helpFieldGoalsPercentage') }} as help_field_goals_percentage,
    {{ json_text('matchups.matchup', '$.statistics.matchupFreeThrowsMade') }} as matchup_free_throws_made,
    {{ json_text('matchups.matchup', '$.statistics.matchupFreeThrowsAttempted') }} as matchup_free_throws_attempted,
    {{ json_text('matchups.matchup', '$.statistics.shootingFouls') }} as shooting_fouls
from matchups
