"""The naming standard (ADR 0034), checked on the generated schema.

A name says what a table or column holds, and ``meta.source`` says where a column came from.
Every model is checked unless it is in ``ops/naming_legacy.txt``, the tables that existed before
the standard. A table leaves that file when it is brought to the standard; none may be added.

    uv run python -m ops.naming
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "web" / "src" / "generated" / "schema.json"
LEGACY = ROOT / "ops" / "naming_legacy.txt"

# Who the row came from: the first word of a bronze table.
SOURCES = ("ai", "bref", "espn", "league", "manual", "odds", "rss", "sleeper", "stats", "youtube")
# What one row is about: the first word of a silver table.
ENTITIES = ("event", "game", "official", "player", "season", "shot", "standing", "team")
GOLD = ("dim", "fct", "int", "mart")
# The part of a column name that is wrong, and what the standard writes in its place.
WRONG: tuple[tuple[str, str], ...] = (
    (r"(^|_)(percentage|percent|perc)(_|$)", "a ratio from 0 to 1 ends in _pct"),
    (
        r"(^|_)(avg|average|mean)(_|$)|_pg$",
        "an average says per what: _per_game, _per_36, _per_100",
    ),
    (
        r"(^|_)(pts|reb|ast|stl|blk|tov|fgm|fga|fg3m|fg3a|ftm|fta|pf)(_|$)",
        "write the statistic out",
    ),
    (r"^(person|athlete)_id$", "the league's player id is player_id"),
    (r"(^|_)(flag|ind)$|^flag_", "a yes or no starts with is_ or has_"),
)
SNAKE = re.compile(r"^_?[a-z][a-z0-9]*(_[a-z0-9]+)*$")
# Columns that carry the pipeline's own bookkeeping, named by the pipeline.
OWN = re.compile(r"^_|_sk$|_key$|^league$|^season$")


def legacy() -> set[str]:
    lines = LEGACY.read_text(encoding="utf-8").splitlines()
    return {line for line in lines if line and not line.startswith("#")}


def _table_problems(layer: str, model: dict[str, Any]) -> list[str]:
    name = str(model["name"])
    first = name.split("_", 1)[0]
    allowed = {"bronze": SOURCES, "silver": ENTITIES, "gold": GOLD}.get(layer)
    out = []
    if allowed and (first not in allowed or "_" not in name):
        out.append(f"{name}: a {layer} table starts with one of {', '.join(allowed)}")
    if layer == "gold" and first in ("dim", "fct", "mart") and not model.get("grain"):
        out.append(f"{name}: no grain; the key must name the columns one row is unique by")
    return out


def problems(schema: dict[str, Any], skip: set[str]) -> list[str]:
    """Every departure from the standard, as ``table.column: what to write instead``."""
    models = [(str(x["name"]), m) for x in schema["layers"] for m in x["models"]]
    columns = {str(m["name"]): {c["name"] for c in m["columns"]} for _, m in models}
    out: list[str] = []
    for layer, model in models:
        table = str(model["name"])
        if table in skip or layer == "ops":
            continue
        out.extend(_table_problems(layer, model))
        if layer == "bronze":
            continue  # bronze keeps the source's own field names, so a value can be looked up there
        for col in model["columns"]:
            name = str(col["name"])
            where = f"{table}.{name}"
            if not SNAKE.match(name):
                out.append(f"{where}: lower case words joined by _")
            out.extend(f"{where}: {say}" for wrong, say in WRONG if re.search(wrong, name))
            if str(col.get("type", "")).startswith("bool") and not name.startswith(("is_", "has_")):
                out.append(f"{where}: a yes or no starts with is_ or has_")
            if not str(col.get("description", "")).strip():
                out.append(f"{where}: no description")
            if OWN.search(name):
                continue
            out.extend(_source_problems(where, str(col.get("meta", {}).get("source", "")), columns))
    return out


def _source_problems(where: str, source: str, columns: dict[str, set[str]]) -> list[str]:
    if not source:
        return [f"{where}: no meta.source (table.column it is read from, or derived: how)"]
    if source.startswith("derived: ") and len(source) > len("derived: "):
        return []
    out = []
    for ref in (part.strip() for part in source.split(",")):
        table, _, column = ref.partition(".")
        if column not in columns.get(table, set()):
            out.append(f"{where}: meta.source {ref} is not a column of a model")
    return out


def main() -> int:
    found = problems(json.loads(SCHEMA.read_text(encoding="utf-8")), legacy())
    for problem in found:
        print(f"::error::{problem}")
    print(f"{len(found)} departure(s) from the naming standard (docs/adr/0034-naming-standard.md)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
