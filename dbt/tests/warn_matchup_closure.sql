{{ config(severity='warn', tags=['quality', 'closure']) }}

-- Names the games whose matchups do not reconcile with the box score, a row per game and team. A
-- team's shots over all matchups come within five of the box score's and its points within ten;
-- everyone who played five minutes was guarded and guarded someone; and nobody's matchup time, on
-- either side of the ball, is below zero or longer than their time on the floor. A team missing
-- from the feed fails all but the last. In the three games sampled when this was written the
-- widest team gaps were one shot and five points, and matchup time was 30% to 48% of floor time.
with offense as (

    select
        player_game_sk,
        sum(points) as points,
        sum(field_goals_attempted) as field_goals_attempted,
        sum(matchup_minutes) as matchup_minutes,
        min(matchup_minutes) as shortest
    from {{ ref('fct_player_game_matchup') }}
    group by player_game_sk

),

defense as (

    select
        defender_player_game_sk,
        sum(matchup_minutes) as matchup_minutes
    from {{ ref('fct_player_game_matchup') }}
    group by defender_player_game_sk

),

team as (

    select
        b.game_id,
        b.team_id,
        sum(b.points) as box_points,
        coalesce(sum(o.points), 0) as matchup_points,
        sum(b.field_goals_attempted) as box_field_goals_attempted,
        coalesce(sum(o.field_goals_attempted), 0) as matchup_field_goals_attempted,
        sum(case when b.minutes >= 5 and (o.player_game_sk is null or d.defender_player_game_sk is null) then 1 else 0 end)
            as players_without_matchups,
        sum(case when o.shortest < 0
            or o.matchup_minutes > coalesce(b.minutes, 0)
            or d.matchup_minutes > coalesce(b.minutes, 0) then 1 else 0 end) as players_with_impossible_time
    from {{ ref('fct_player_game') }} as b
    left join offense as o
        on o.player_game_sk = b.player_game_sk
    left join defense as d
        on d.defender_player_game_sk = b.player_game_sk
    where b.game_sk in (select game_sk from {{ ref('fct_player_game_matchup') }})
    group by b.game_id, b.team_id

)

select *
from team
where abs(box_field_goals_attempted - matchup_field_goals_attempted) > 5
    or abs(box_points - matchup_points) > 10
    or players_without_matchups > 0
    or players_with_impossible_time > 0
