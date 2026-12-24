{{ config(partition_by=(['league', 'season'] if target.type == 'databricks' else none)) }}

{# Raw espn `depthcharts` payloads parsed to rows: chart, position and place in the list; values stay text until silver.  #}

with files as (

    select *, {{ sha256('landed.payload') }} as _payload_hash
    from ({{ landing_files('espn', 'depthcharts') }}) as landed
    {{ bronze_incremental_filter() }}

),

charts as (

    select
        files.*,
        {{ json_rows_numbered('files.payload', '$.depthchart', 'chart_index', 'chart') }}
    from files

),

positions as (

    select
        charts.*,
        {{ json_values('charts.chart', '$.positions') }} as listed
    from charts

),

athletes as (

    select
        positions.*,
        {{ json_rows_numbered('positions.listed', '$.athletes', 'athlete_index', 'athlete') }}
    from positions

)

select
    athletes._source_file,
    athletes.league,
    athletes.season,
    athletes._ingest_date,
    athletes.request_key,
    athletes._payload_hash,
    {{ json_text('athletes.payload', '$.team.id') }} as team_id,
    {{ json_text('athletes.payload', '$.timestamp') }} as answered_at,
    cast(athletes.chart_index as integer) as chart_index,
    {{ json_text('athletes.chart', '$.name') }} as chart_name,
    {{ json_text('athletes.listed', '$.position.abbreviation') }} as position,
    cast(athletes.athlete_index as integer) as athlete_index,
    {{ json_text('athletes.athlete', '$.id') }} as athlete_id,
    {{ json_text('athletes.athlete', '$.displayName') }} as display_name
from athletes
