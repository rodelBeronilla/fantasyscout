{{ config(severity='warn', tags=['quality']) }}

-- The players on the current depth charts linked to a league player id reach the good bound of
-- vars.quality_thresholds.listing_links; the rest keep their rows with ESPN's id. They are usually
-- players who have not yet appeared in a game, which is where the crosswalk finds its pairs.
select league, count(distinct espn_player_id) as listed,
    count(distinct case when player_id is not null then espn_player_id end) as linked
from {{ ref('fct_team_day_depth_chart') }}
where is_current
group by league
having count(distinct espn_player_id) >= 10
    and count(distinct case when player_id is not null then espn_player_id end) * 1.0
        / count(distinct espn_player_id) < {{ var('quality_thresholds')['listing_links'][0] }}
