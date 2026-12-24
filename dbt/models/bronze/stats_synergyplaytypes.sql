{{ config(partition_by=(['league', 'season'] if target.type == 'databricks' else none)) }}

{# Raw stats `synergyplaytypes` payloads parsed to rows, one payload per play type and side; values stay text until silver.  #}

with files as (

    select *, {{ sha256('landed.payload') }} as _payload_hash
    from ({{ landing_files('stats', 'synergyplaytypes') }}) as landed
    {{ bronze_incremental_filter() }}

),

rows as (

    select
        files.*,
        {{ stats_headers('files.payload') }} as headers,
        {{ json_rows('files.payload', '$.resultSets[0].rowSet') }} as row
    from files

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
    {{ stats_cell('cells.cell', 'cells.headers', 'SEASON_ID') }} as season_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_ID') }} as player_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAYER_NAME') }} as player_name,
    {{ stats_cell('cells.cell', 'cells.headers', 'TEAM_ID') }} as team_id,
    {{ stats_cell('cells.cell', 'cells.headers', 'TEAM_ABBREVIATION') }} as team_abbreviation,
    {{ stats_cell('cells.cell', 'cells.headers', 'TEAM_NAME') }} as team_name,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLAY_TYPE') }} as play_type,
    {{ stats_cell('cells.cell', 'cells.headers', 'TYPE_GROUPING') }} as type_grouping,
    {{ stats_cell('cells.cell', 'cells.headers', 'PERCENTILE') }} as percentile,
    {{ stats_cell('cells.cell', 'cells.headers', 'GP') }} as gp,
    {{ stats_cell('cells.cell', 'cells.headers', 'POSS_PCT') }} as poss_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'PPP') }} as ppp,
    {{ stats_cell('cells.cell', 'cells.headers', 'FG_PCT') }} as fg_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'FT_POSS_PCT') }} as ft_poss_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'TOV_POSS_PCT') }} as tov_poss_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'SF_POSS_PCT') }} as sf_poss_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'PLUSONE_POSS_PCT') }} as plusone_poss_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'SCORE_POSS_PCT') }} as score_poss_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'EFG_PCT') }} as efg_pct,
    {{ stats_cell('cells.cell', 'cells.headers', 'POSS') }} as poss,
    {{ stats_cell('cells.cell', 'cells.headers', 'PTS') }} as pts,
    {{ stats_cell('cells.cell', 'cells.headers', 'FGM') }} as fgm,
    {{ stats_cell('cells.cell', 'cells.headers', 'FGA') }} as fga,
    {{ stats_cell('cells.cell', 'cells.headers', 'FGMX') }} as fgmx
from cells
