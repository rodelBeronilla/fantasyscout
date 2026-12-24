{{ config(partition_by=(['league', 'season'] if target.type == 'databricks' else none)) }}

{# Raw stats `leaguedashptdefend` payloads for every shot on one game date (request keys overall-<date>), parsed to rows; values stay text until silver. NBA only. #}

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
    where files.request_key like 'overall-%'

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
    {{ stats_cell('cells.cell', 'cells.headers', 'D_FGM') }} as d_fgm,
    {{ stats_cell('cells.cell', 'cells.headers', 'D_FGA') }} as d_fga,
    {{ stats_cell('cells.cell', 'cells.headers', 'D_FG_PCT') }} as d_fg_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'NORMAL_FG_PCT') }} as normal_fg_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'PCT_PLUSMINUS') }} as pct_plusminus
from cells
