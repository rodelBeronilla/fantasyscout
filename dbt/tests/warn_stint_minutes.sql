{{ config(severity='warn', tags=['quality', 'closure']) }}

-- In a game with a rotation, a player's stints add up to the box score's minutes within a tenth of
-- a minute, and everyone who played has stints. In the eight games sampled when this was written
-- the widest gap was half a second (0.008 minutes), the box score's rounding to whole seconds.
select
    b.game_id,
    b.player_id,
    b.minutes as box_minutes,
    f.minutes as stint_minutes
from {{ ref('fct_player_game') }} as b
left join {{ ref('fct_player_game_floor_time') }} as f
    on f.player_game_sk = b.player_game_sk
where b.game_sk in (select game_sk from {{ ref('fct_player_game_floor_time') }})
    and abs(coalesce(b.minutes, 0) - coalesce(f.minutes, 0)) > 0.1
