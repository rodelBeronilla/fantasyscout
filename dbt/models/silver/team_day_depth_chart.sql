{#
  One row per team, day, position and place in the list: the order ESPN lists a team's players in,
  one snapshot per landing day. A player listed at several positions has a row at each. ESPN sends
  one chart per NBA team; were it to send more, the first is the one kept.
#}

select
    league,
    season,
    cast(_ingest_date as date) as observed_date,
    team_id as espn_team_id,
    position,
    athlete_index + 1 as depth_order,
    league || ':' || team_id || ':' || cast(cast(_ingest_date as date) as string) || ':' || position
        || ':' || cast(athlete_index + 1 as string) as team_day_depth_chart_key,
    athlete_id as espn_player_id,
    display_name as player_name,
    _ingest_date = max(_ingest_date) over (partition by league, team_id) as is_current,
    _ingest_date,
    _source_file
from {{ ref('espn_depthcharts') }}
where chart_index = 0
    and athlete_id is not null
    and {{ known_before('cast(_ingest_date as date)') }}
