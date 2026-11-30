{#
  ESPN fantasy's market per player, from the latest landing per league, typed. An ESPN player
  rostered in no league has a null share; the WNBA's average draft position out of season is one
  placeholder for everybody, which gold leaves out of the market rank.
#}

with latest as (

    select *
    from {{ ref('espn_fantasy_players') }}
    where espn_player_id is not null
        and {{ known_before('cast(_ingest_date as date)') }}
    qualify _ingest_date = max(_ingest_date) over (partition by league)

)

select
    league || ':' || espn_player_id as market_key,
    league,
    season,
    espn_player_id,
    full_name,
    espn_team_id,
    -- ESPN's NBA lineup-slot ids as the labels Yahoo shows (D11-9): "PG,G,UTIL". The combined
    -- slots (7 to 10) and the bench and IR slots (12, 13) add nothing the labels do not say. The
    -- WNBA's slot ids are not the NBA's, so a WNBA player has none.
    case
        when league = 'nba' and eligible_slots is not null then nullif(concat_ws(',',
            {%- set labels = [(0, 'PG'), (1, 'SG'), (5, 'G'), (2, 'SF'), (3, 'PF'), (6, 'F'), (4, 'C'), (11, 'UTIL')] %}
            {%- for id, label in labels %}
            case when ',' || replace(replace(replace(eligible_slots, '[', ','), ']', ','), ' ', '') || ',' like '%,{{ id }},%' then '{{ label }}' end{{ "," if not loop.last }}
            {%- endfor %}
        ), '')
    end as espn_slots,
    try_cast(percent_owned as double) as percent_owned,
    try_cast(percent_started as double) as percent_started,
    try_cast(average_draft_position as double) as average_draft_position,
    try_cast(auction_value_average as double) as auction_value_average,
    try_cast(percent_owned_change as double) as percent_owned_change,
    try_cast(espn_rank_standard as integer) as espn_rank_standard,
    try_cast(espn_rank_roto as integer) as espn_rank_roto,
    cast(_ingest_date as date) as observed_date
from latest
qualify row_number() over (partition by league, espn_player_id order by _source_file desc) = 1
