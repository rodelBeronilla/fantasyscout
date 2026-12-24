{{ config(partition_by=(['league', 'season'] if target.type == 'databricks' else none)) }}

{# The inactive lists of raw stats `boxscoresummaryv3` payloads parsed to rows; values stay text until silver.  #}

with files as (

    select *, {{ sha256('landed.payload') }} as _payload_hash
    from ({{ landing_files('stats', 'boxscoresummaryv3') }}) as landed
    {{ bronze_incremental_filter() }}

),

players as (

    {% for side in ('home', 'away') %}
    select
        files.*,
        '{{ side }}' as side,
        {{ json_text('files.payload', '$.boxScoreSummary.' ~ side ~ 'Team.teamId') }} as team_id,
        {{ json_text('files.payload', '$.boxScoreSummary.' ~ side ~ 'Team.teamTricode') }} as team_tricode,
        {{ json_rows('files.payload', '$.boxScoreSummary.' ~ side ~ 'Team.inactives') }} as player
    from files
    {% if not loop.last %}union all{% endif %}
    {% endfor %}

)

select
    players._source_file,
    players.league,
    players.season,
    players._ingest_date,
    players.request_key,
    players._payload_hash,
    {{ json_text('players.payload', '$.boxScoreSummary.gameId') }} as game_id,
    players.side,
    players.team_id,
    players.team_tricode,
    {{ json_text('players.player', '$.personId') }} as person_id,
    {{ json_text('players.player', '$.firstName') }} as first_name,
    {{ json_text('players.player', '$.familyName') }} as family_name,
    {{ json_text('players.player', '$.jerseyNum') }} as jersey_num
from players
