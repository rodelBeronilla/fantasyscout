"""One file per NBA team for the current season: who was on the floor when, and who was out.

``floor/nba/<team_id>.json`` holds, for each of the team's games by game id, the game's length and
two teams, the file's own first. A team has its inactive list, each player with their minutes a
game this season; the file's own team also has every player's stints as [start minute, end minute,
points, plus-minus]. One file per team, not per game, keeps a build to 30 uploads.

A game whose rotation has not been collected is left out, so a page can tell "not collected" from
"nobody played". So is a game whose stints are not to be trusted: the league's feed sends a few
broken ones (a whole team missing in 0022600260, stints that run backwards in 0022601215), and
``warn_stint_minutes`` names those that disagree with the box score.
"""

from __future__ import annotations

from typing import Any

from export.encode import rows_of
from export.source import GoldSource

LEAGUE = "nba"
REGULATION = 48
# How far apart two times may be, in minutes, before a game counts as broken.
SLACK = 0.1
SEASON_SQL = (
    f"select max(season) as season from gold.fct_player_game_stint where league = '{LEAGUE}'"
)
STINTS_SQL = """
select game_id, team_id, player_id, start_minute, end_minute, points, plus_minus
from gold.fct_player_game_stint
where league = '{league}' and season = '{season}'
order by game_id, team_id, player_id, stint_number
"""
BOX_SQL = """
select game_id, player_id, minutes
from gold.fct_player_game
where league = '{league}' and season = '{season}'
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

Stints = dict[tuple[str, str, str], list[dict[str, Any]]]  # by game, team and player, in order


def broken_games(stints: Stints, box: list[dict[str, Any]]) -> set[str]:
    """Games with a stint that runs backwards or overlaps the one before, or with any player whose
    stints do not add up to the box score's minutes; a player in only one of the two counts."""
    broken: set[str] = set()
    minutes: dict[tuple[str, str], float] = {}
    for (game_id, _, player_id), played in stints.items():
        last = 0.0
        for s in played:
            start, end = s["start_minute"], s["end_minute"]
            if start is None or end is None or end < start or start < last - SLACK:
                broken.add(game_id)
                break
            last = end
            key = (game_id, player_id)
            minutes[key] = minutes.get(key, 0.0) + end - start
    listed = {(b["game_id"], b["player_id"]): b["minutes"] or 0.0 for b in box}
    collected = {game_id for game_id, _, _ in stints}
    for key in minutes.keys() | listed.keys():
        if key[0] in collected and abs(minutes.get(key, 0.0) - listed.get(key, 0.0)) > SLACK:
            broken.add(key[0])
    return broken


def floor_files(source: GoldSource) -> dict[str, dict[str, Any]]:
    """Each team's games, by team id."""
    season = rows_of(source.query(SEASON_SQL))[0]["season"]
    if season is None:
        return {}

    def rows(sql: str) -> list[dict[str, Any]]:
        return rows_of(source.query(sql.format(league=LEAGUE, season=season)))

    stints: Stints = {}
    for s in rows(STINTS_SQL):
        stints.setdefault((s["game_id"], s["team_id"], s["player_id"]), []).append(s)
    broken = broken_games(stints, rows(BOX_SQL))

    games: dict[str, dict[str, dict[str, Any]]] = {}
    ends: dict[str, float] = {}
    for (game_id, team_id, player_id), played in stints.items():
        if game_id in broken:
            continue
        team = games.setdefault(game_id, {}).setdefault(team_id, {"stints": {}, "out": []})
        team["stints"][player_id] = [
            [round(s["start_minute"], 2), round(s["end_minute"], 2), s["points"], s["plus_minus"]]
            for s in played
        ]
        ends[game_id] = max(ends.get(game_id, 0.0), played[-1]["end_minute"])
    for o in rows(OUT_SQL):
        listed = games.get(o["game_id"], {}).get(o["team_id"])
        if listed is not None:
            usual = None if o["usual"] is None else round(o["usual"], 1)
            listed["out"].append({"name": o["player_name"], "usual": usual})

    files: dict[str, dict[str, Any]] = {}
    for game_id, teams in games.items():
        length = max(REGULATION, round(ends[game_id]))
        for team_id, own in teams.items():
            others = [{"stints": {}, "out": t["out"]} for k, t in teams.items() if k != team_id]
            files.setdefault(team_id, {})[game_id] = {"minutes": length, "teams": [own, *others]}
    return files
