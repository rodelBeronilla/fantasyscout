{{ config(partition_by=(['league', 'season'] if target.type == 'databricks' else none)) }}

{# Raw stats `gamerotation` payloads parsed to rows, one result set per team; values stay text until silver.  #}

with files as (

    select *, {{ sha256('landed.payload') }} as _payload_hash
    from ({{ landing_files('stats', 'gamerotation') }}) as landed
    {{ bronze_incremental_filter() }}

),

rows as (

    {% for team in (0, 1) %}
    select
        files.*,
        {{ json_text('files.payload', '$.resultSets[' ~ team ~ '].name') }} as result_set,
        {{ stats_headers('files.payload', team) }} as headers,
        {{ json_rows('files.payload', '$.resultSets[' ~ team ~ '].rowSet') }} as row
    from files
    {% if not loop.last %}union all{% endif %}
    {% endfor %}

),

cells as (

    select
        rows.*,
        {{ stats_row_values('rows.row') }} as cell
    from rows

)

select
    cells._source_file,
    cells.league,
    cells.season,
    cells._ingest_date,
    cells.request_key,
    cells._payload_hash,
    cells.result_set,
    {{ stats_cell('cells.cell', 'cells.headers', 'GAME_ID') }} as game_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'TEAM_ID') }} as team_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'TEAM_CITY') }} as team_city,
    {{ stats_cell('cells.cell', 'cells.headers', 'TEAM_NAME') }} as team_name,
    {{ stats_cell('cells.cell', 'cells.headers', 'PERSON_ID') }} as person_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_FIRST') }} as player_first,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_LAST') }} as player_last,
    {{ stats_cell('cells.cell', 'cells.headers', 'IN_TIME_REAL') }} as in_time_real,
    {{ stats_cell('cells.cell', 'cells.headers', 'OUT_TIME_REAL') }} as out_time_real,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_PTS') }} as player_pts,
    {{ stats_cell('cells.cell', 'cells.headers', 'PT_DIFF') }} as pt_diff,
    {{ stats_cell('cells.cell', 'cells.headers', 'USG_PCT') }} as usg_pct
from cells
