{{ config(severity='warn', tags=['quality']) }}

-- A play type of the newest season whose newest file has 400 rows or more: the source seems to
-- stop there. 2025-26 spot-ups held exactly 400 rows, one per player and none for the second team
-- of a traded one, where the shorter isolation file has a row for each team (checked 2026-12-23).
select league, season, season_type, play_type, side, count(*) as player_rows
from {{ ref('player_day_play_type') }}
where is_latest
    and season = (select max(season) from {{ ref('player_day_play_type') }})
group by league, season, season_type, play_type, side
having count(*) >= 400
