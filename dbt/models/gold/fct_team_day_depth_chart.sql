{#
  Team x day x position x place in the list: who ESPN lists first, second and third at each
  position, one snapshot per day the chart was collected; is_current marks each team's newest. NBA
  only. ESPN players are linked through the player crosswalk. One it does not hold (a player who has
  not yet appeared in a matched game) keeps the row, with ESPN's id and name and no player_id.
#}

select
    {{ sk(['d.league', 'd.espn_team_id', 'cast(d.observed_date as string)', 'd.position', 'cast(d.depth_order as string)']) }} as team_day_depth_chart_sk,
    p.player_sk,
    t.team_sk,
    d.league,
    d.season,
    d.observed_date,
    tx.stats_team_id as team_id,
    d.espn_team_id,
    d.position,
    d.depth_order,
    px.stats_player_id as player_id,
    d.espn_player_id,
    d.player_name,
    d.is_current,
    d._ingest_date
from {{ ref('team_day_depth_chart') }} as d
left join {{ ref('team_xwalk') }} as tx
    on tx.league = d.league and tx.espn_team_id = d.espn_team_id
left join {{ ref('dim_team') }} as t
    on t.league = d.league and t.season = d.season and t.team_id = tx.stats_team_id
left join {{ ref('player_xwalk') }} as px
    on px.league = d.league and px.espn_player_id = d.espn_player_id
left join {{ ref('dim_player') }} as p
    on p.league = d.league and p.stats_player_id = px.stats_player_id
    and d.observed_date >= p.valid_from and (p.valid_to is null or d.observed_date <= p.valid_to)
