{#
  One row per inactive player per game, from the league's box score summary. A game's list all
  comes from its newest landing. The feed names the player and gives no reason.
#}

select
    league,
    season,
    game_id,
    team_id,
    person_id as player_id,
    league || ':' || game_id || ':' || person_id as player_game_key,
    concat_ws(' ', first_name, family_name) as player_name,
    _ingest_date,
    _source_file
from ({{ latest_snapshot(ref('stats_boxscoresummaryv3_inactives')) }}) as newest_stats_boxscoresummaryv3_inactives
where game_id is not null and person_id is not null
