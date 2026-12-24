{{ config(severity='warn', tags=['quality', 'closure']) }}

-- Names the games in which the shots a team's players defended are more than five off the shots its
-- opponent took, a team missing from the feed included. In the three games sampled when this was
-- written every team was within one: a shot can have no defender.
with defended as (

    select game_id, team_id, sum(defended_field_goals_attempted) as defended_field_goals_attempted
    from {{ ref('fct_player_game_shot_defense') }}
    where defended_field_goals_attempted is not null
    group by game_id, team_id

),

team as (

    select game_id, team_id, sum(field_goals_attempted) as field_goals_attempted
    from {{ ref('fct_player_game') }}
    group by game_id, team_id

)

select
    t.game_id,
    t.team_id,
    coalesce(d.defended_field_goals_attempted, 0) as defended_field_goals_attempted,
    o.field_goals_attempted as opponent_field_goals_attempted
from team as t
inner join team as o
    on o.game_id = t.game_id and o.team_id <> t.team_id
left join defended as d
    on d.game_id = t.game_id and d.team_id = t.team_id
where t.game_id in (select game_id from defended)
    and abs(coalesce(d.defended_field_goals_attempted, 0) - o.field_goals_attempted) > 5
