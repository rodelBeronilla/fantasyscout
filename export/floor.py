"""One small file per NBA game of the current season: who was on the floor when, and who was out.

``floor/nba/<game_id>.json`` holds the game's length and, for each team, every player's stints as
[start minute, end minute, points, plus-minus] and the team's inactive list with each player's
minutes a game that season. A game whose rotation has not been collected has no file, so a page
can tell "not collected" from "nobody played". Neither has a game whose stints disagree with the
box score: the league's feed sends a few broken ones (a whole team missing in 0022600260, stints
that run backwards in 0022601215), and ``warn_stint_minutes`` names them.
"""

from __future__ import annotations

from typing import Any

from export.encode import rows_of
from export.source import GoldSource

LEAGUE = "nba"
REGULATION = 48
SEASON_SQL = (
    f"select max(season) as season from gold.fct_player_game_stint where league = '{LEAGUE}'"
)
STINTS_SQL = """
select game_id, team_id, player_id, start_minute, end_minute, points, plus_minus
from gold.fct_player_game_stint
where league = '{league}' and season = '{season}'
order by game_id, team_id, player_id, stint_number
"""
# Games where a player's stints and box score minutes differ by more than a tenth of a minute, as
# in dbt/tests/warn_stint_minutes.sql: a player with minutes and no stints counts too.
BROKEN_SQL = """
select distinct b.game_id
from gold.fct_player_game as b
left join (
    select game_id, player_id, sum(end_minute - start_minute) as minutes
    from gold.fct_player_game_stint
    where league = '{league}' and season = '{season}'
    group by game_id, player_id
) as s
    on s.game_id = b.game_id and s.player_id = b.player_id
where b.league = '{league}' and b.season = '{season}'
    and abs(coalesce(b.minutes, 0) - coalesce(s.minutes, 0)) > 0.1
"""
OUT_SQL = """
select i.game_id, i.team_id, i.player_id, i.player_name, avg(g.minutes) as usual
from gold.fct_player_game_inactive as i
left join gold.fct_player_game as g
    on g.league = i.league and g.season = i.season and g.player_id = i.player_id and g.minutes > 0
where i.league = '{league}' and i.season = '{season}'
group by i.game_id, i.team_id, i.player_id, i.player_name
order by i.game_id, i.team_id, usual desc nulls last, i.player_name
"""


def floor_files(source: GoldSource) -> dict[str, dict[str, Any]]:
    """The payload of every game whose stints match its box score, by game id."""
    season = rows_of(source.query(SEASON_SQL))[0]["season"]
    if season is None:
        return {}
    broken = {
        row["game_id"]
        for row in rows_of(source.query(BROKEN_SQL.format(league=LEAGUE, season=season)))
    }
    games: dict[str, dict[str, dict[str, Any]]] = {}
    ends: dict[str, float] = {}
    for s in rows_of(source.query(STINTS_SQL.format(league=LEAGUE, season=season))):
        if s["game_id"] in broken:
            continue
        team = games.setdefault(s["game_id"], {}).setdefault(
            s["team_id"], {"stints": {}, "out": []}
        )
        team["stints"].setdefault(s["player_id"], []).append(
            [round(s["start_minute"], 2), round(s["end_minute"], 2), s["points"], s["plus_minus"]]
        )
        ends[s["game_id"]] = max(ends.get(s["game_id"], 0.0), s["end_minute"])
    for o in rows_of(source.query(OUT_SQL.format(league=LEAGUE, season=season))):
        listed = games.get(o["game_id"], {}).get(o["team_id"])
        if listed is not None:
            usual = None if o["usual"] is None else round(o["usual"], 1)
            listed["out"].append({"name": o["player_name"], "usual": usual})
    return {
        game_id: {"minutes": max(REGULATION, round(ends[game_id])), "teams": list(teams.values())}
        for game_id, teams in games.items()
    }
