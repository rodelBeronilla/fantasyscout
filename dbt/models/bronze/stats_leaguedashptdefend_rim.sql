{{ config(partition_by=(['league', 'season'] if target.type == 'databricks' else none)) }}

{# Raw stats `leaguedashptdefend` payloads for shots from less than six feet on one game date (request keys rim-<date>), parsed to rows; values stay text until silver. NBA only. #}

with files as (

    select *, {{ sha256('landed.payload') }} as _payload_hash
    from ({{ landing_files('stats', 'leaguedashptdefend') }}) as landed
    {{ bronze_incremental_filter() }}

),

rows as (

    select
        files.*,
        {{ stats_headers('files.payload') }} as headers,
        {{ json_rows('files.payload', '$.resultSets[0].rowSet') }} as row
    from files
    where files.request_key like 'rim-%'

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
    {{ stats_cell('cells.cell', 'cells.headers', 'CLOSE_DEF_PERSON_ID') }} as close_def_person_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_NAME') }} as player_name,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_LAST_TEAM_ID') }} as player_last_team_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_LAST_TEAM_ABBREVIATION') }} as player_last_team_abbreviation,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_POSITION') }} as player_position,
    {{ stats_cell('cells.cell', 'cells.headers', 'AGE') }} as age,
    {{ stats_cell('cells.cell', 'cells.headers', 'GP') }} as gp,
    {{ stats_cell('cells.cell', 'cells.headers', 'G') }} as g,
    {{ stats_cell('cells.cell', 'cells.headers', 'FREQ') }} as freq,
    {{ stats_cell('cells.cell', 'cells.headers', 'FGM_LT_06') }} as fgm_lt_06,
    {{ stats_cell('cells.cell', 'cells.headers', 'FGA_LT_06') }} as fga_lt_06,
    {{ stats_cell('cells.cell', 'cells.headers', 'LT_06_PCT') }} as lt_06_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'NS_LT_06_PCT') }} as ns_lt_06_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLUSMINUS') }} as plusminus
from cells
