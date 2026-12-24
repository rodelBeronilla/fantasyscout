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
            "create table gold.fct_player_game (league text, season text, player_id text,"
            " minutes double)"
        )
    return path


def fill(path: Path, *statements: str) -> DuckDBSource:
    """The warehouse with rows added, opened to read."""
    with duckdb.connect(str(path)) as con:
        for sql in statements:
            con.execute(sql)
    return DuckDBSource(path)


def stint(game: str, player: str, n: int, start: float, end: float, **more: object) -> str:
    row = {"season": "2026-27", "team": "10", "points": 2, "pm": -1, **more}
    values = STINT.format(game=game, player=player, n=n, start=start, end=end, **row)
    return f"insert into gold.fct_player_game_stint values {values}"


def test_a_game_holds_each_players_stints_and_who_was_out(warehouse: Path) -> None:
    source = fill(
        warehouse,
        stint("g1", "1", 2, 20.004, 53.0),
        stint("g1", "1", 1, 0, 9.256),
        stint("g1", "2", 1, 0, 48, team="20"),
        "insert into gold.fct_player_game_inactive values"
        " ('nba', '2026-27', 'g1', '10', '7', 'New Player'),"
        " ('nba', '2026-27', 'g1', '10', '8', 'Usual Starter')",
        # A game not played does not lower the average, and another season does not count.
        "insert into gold.fct_player_game values ('nba', '2026-27', '8', 30),"
        " ('nba', '2026-27', '8', 33), ('nba', '2026-27', '8', 0), ('nba', '2025-26', '8', 5)",
    )
    game = floor_files(source)["g1"]
    source.close()
    assert game["minutes"] == 53, "overtime runs on"
    assert game["teams"][0]["stints"] == {"1": [[0.0, 9.26, 2, -1], [20.0, 53.0, 2, -1]]}
    assert game["teams"][0]["out"] == [
        {"name": "Usual Starter", "usual": 31.5},
        {"name": "New Player", "usual": None},
    ]
    assert game["teams"][1]["out"] == []


def test_a_game_without_a_rotation_has_no_file(warehouse: Path) -> None:
    source = fill(
        warehouse,
        stint("old", "1", 1, 0, 48, season="2024-25"),
        stint("g1", "1", 1, 0, 48),
        "insert into gold.fct_player_game_inactive values"
        " ('nba', '2026-27', 'g2', '10', '7', 'Someone')",
    )
    files = floor_files(source)
    source.close()
    assert list(files) == ["g1"], "only this season's collected games"


def test_no_stints_at_all_is_no_files(warehouse: Path) -> None:
    source = fill(warehouse)
    assert floor_files(source) == {}
    source.close()
