"""Every table outside the legacy list meets the naming standard (ADR 0034)."""

from __future__ import annotations

import json
from typing import Any

from ops import naming


def _col(name: str, source: str = "stats_gamerotation.in_time_real", **over: Any) -> dict[str, Any]:
    return {"name": name, "type": "double", "description": "x", "meta": {"source": source}, **over}


def _schema(layer: str, table: str, *cols: dict[str, Any], grain: bool = True) -> dict[str, Any]:
    raw = {"name": "stats_gamerotation", "columns": [{"name": "in_time_real"}], "grain": None}
    model = {"name": table, "columns": list(cols), "grain": {"key": "k"} if grain else None}
    return {
        "layers": [{"name": "bronze", "models": [raw]}, {"name": layer, "models": [model]}],
    }


def test_the_schema_meets_the_standard() -> None:
    schema = json.loads(naming.SCHEMA.read_text(encoding="utf-8"))
    assert naming.problems(schema, naming.legacy()) == []


def test_the_legacy_list_names_only_tables_that_exist() -> None:
    """A renamed or removed table leaves the list, so the list can only shrink."""
    schema = json.loads(naming.SCHEMA.read_text(encoding="utf-8"))
    tables = {m["name"] for layer in schema["layers"] for m in layer["models"]}
    assert naming.legacy() <= tables


def test_a_table_that_meets_the_standard_has_no_problems() -> None:
    good = _schema(
        "silver",
        "player_game_stint",
        _col("player_id"),
        _col("stint_seconds", "derived: out less in, tenths of a second to seconds"),
        _col("is_starter", type="boolean"),
        _col("free_throw_pct"),
        _col("_ingest_date", ""),
        _col("player_game_key", ""),
    )
    assert naming.problems(good, set()) == []


def test_each_departure_is_named_with_what_to_write() -> None:
    wrong = {
        "usage_percentage": "_pct",
        "percent_owned": "_pct",
        "points_avg_5": "_per_game",
        "pts": "write the statistic out",
        "person_id": "player_id",
        "PlayerId": "lower case",
    }
    for name, say in wrong.items():
        found = naming.problems(_schema("silver", "player_game_x", _col(name)), set())
        assert any(say in p for p in found), (name, found)
    yes_no = _schema("silver", "player_game_x", _col("starter", type="boolean"))
    assert "is_ or has_" in naming.problems(yes_no, set())[0]


def test_a_column_says_where_it_came_from() -> None:
    def found(source: str) -> list[str]:
        return naming.problems(_schema("silver", "player_game_x", _col("points", source)), set())

    assert "no meta.source" in found("")[0]
    assert "is not a column" in found("stats_gamerotation.nothing")[0]
    assert found("derived: ") and not found("derived: the sum of the stints")


def test_table_names_say_the_layer_and_gold_has_a_key() -> None:
    assert naming.problems(_schema("bronze", "nba_rotation"), set())
    assert naming.problems(_schema("silver", "stints"), set())
    assert "no grain" in naming.problems(_schema("gold", "fct_player_x", grain=False), set())[0]
    assert naming.problems(_schema("silver", "stints"), {"stints", "stats_gamerotation"}) == []
