"""The per-game time on the floor files (export/floor.py)."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from export.floor import floor_files
from export.source import DuckDBSource

STINT = "('nba', '{season}', '{game}', '{team}', '{player}', {n}, {start}, {end}, {points}, {pm})"


@pytest.fixture
def warehouse(tmp_path: Path) -> Path:
    path = tmp_path / "w.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute("create schema gold")
        con.execute(
            "create table gold.fct_player_game_stint (league text, season text, game_id text,"
            " team_id text, player_id text, stint_number int, start_minute double,"
            " end_minute double, points int, plus_minus int)"
        )
        con.execute(
            "create table gold.fct_player_game_inactive (league text, season text, game_id text,"
            " team_id text, player_id text, player_name text)"
        )
        con.execute(
            "create table gold.fct_player_game (league text, season text, game_id text,"
            " player_id text, minutes double)"
        )
    return path


def fill(path: Path, *statements: str) -> DuckDBSource:
    """The warehouse with rows added, opened to read."""
    with duckdb.connect(str(path)) as con:
        for sql in statements:
            con.execute(sql)
    return DuckDBSource(path)


def stint(game: str, player: str, n: int, start: float, end: object, **more: object) -> str:
    row = {"season": "2026-27", "team": "10", "points": 2, "pm": -1, **more}
    values = STINT.format(game=game, player=player, n=n, start=start, end=end, **row)
    return f"insert into gold.fct_player_game_stint values {values}"


def box(game: str, player: str, minutes: object) -> str:
    row = f"'nba', '2026-27', '{game}', '{player}', {minutes}"
    return f"insert into gold.fct_player_game values ({row})"


def test_a_teams_file_holds_its_stints_and_who_was_out_on_both_sides(warehouse: Path) -> None:
    source = fill(
        warehouse,
        stint("g1", "1", 2, 20.004, 53.0),
        stint("g1", "1", 1, 0, 9.256),
        stint("g1", "2", 1, 0, 48, team="20"),
        box("g1", "1", 42.25),
        box("g1", "2", 48),
        "insert into gold.fct_player_game_inactive values"
        " ('nba', '2026-27', 'g1', '10', '7', 'New Player'),"
        " ('nba', '2026-27', 'g1', '10', '8', 'Usual Starter')",
        # A game not played does not lower the average, and another season does not count.
        box("e1", "8", 30),
        box("e2", "8", 33),
        box("e3", "8", 0),
        "insert into gold.fct_player_game values ('nba', '2025-26', 'e0', '8', 5)",
    )
    files = floor_files(source)
    source.close()
    out = [{"name": "Usual Starter", "usual": 31.5}, {"name": "New Player", "usual": None}]
    assert set(files) == {"10", "20"}
    assert files["10"]["g1"] == {
        "minutes": 53,  # overtime runs on
        "teams": [
            {"stints": {"1": [[0.0, 9.26, 2, -1], [20.0, 53.0, 2, -1]]}, "out": out},
            {"stints": {}, "out": []},
        ],
    }
    own, other = files["20"]["g1"]["teams"]
    assert own["stints"] == {"2": [[0.0, 48.0, 2, -1]]}
    assert other == {"stints": {}, "out": out}


def test_only_this_seasons_collected_games(warehouse: Path) -> None:
    source = fill(
        warehouse,
        stint("old", "1", 1, 0, 48, season="2024-25"),
        stint("g1", "1", 1, 0, 48),
        box("g1", "1", 48),
        box("g2", "1", 30),
        "insert into gold.fct_player_game_inactive values"
        " ('nba', '2026-27', 'g2', '10', '7', 'Someone')",
    )
    files = floor_files(source)
    source.close()
    assert list(files["10"]) == ["g1"]


def test_no_stints_at_all_is_no_files(warehouse: Path) -> None:
    source = fill(warehouse)
    assert floor_files(source) == {}
    source.close()


def test_a_game_with_broken_stints_is_left_out(warehouse: Path) -> None:
    whole = ("good", "short", "missing", "extra")
    source = fill(
        warehouse,
        *(stint(game, "1", 1, 0, 48) for game in whole),
        box("good", "1", 48.05),
        box("good", "9", "null"),  # on the roster, did not play
        box("short", "1", 47.5),
        box("missing", "1", 48),
        box("missing", "2", 20),  # played, and the feed has no stint
        box("extra", "1", 48),
        stint("extra", "3", 1, 0, 5),  # a stint, and no box score row
        stint("no box", "1", 1, 0, 48),
        # These add up to the box score, and cannot have happened.
        stint("backwards", "1", 1, 0, 30),
        stint("backwards", "1", 2, 40, 30),
        box("backwards", "1", 20),
        stint("overlap", "1", 1, 0, 20),
        stint("overlap", "1", 2, 10, 20),
        box("overlap", "1", 30),
        stint("open", "1", 1, 0, 20),
        stint("open", "1", 2, 30, "null"),
        box("open", "1", 20),
    )
    files = floor_files(source)
    source.close()
    assert list(files["10"]) == ["good"]
