"""Prove a point-in-time build cuts exactly what came after its date, and nothing before (#752).

    uv run python -m ops.point_in_time_check   # after the sample build (dbt/fantasyscout.duckdb)

Rebuilds the lakehouse from scratch twice into new DuckDB files, with ``point_in_time: true``:

- as of the sample's first game day: no dated table may hold a row on or after it (the injury
  feeds, cut at that morning, none after it nor any report published after the morning cut), and
  a source that keeps only its newest file must be empty;
- as of the day after its last game: still no row on or after it, and every event table must
  keep every row the full build has before it, so an over-cut (a game log cut by the day a
  backfill landed it) fails too.

In both, a reference table no build cuts (birth dates) must keep every row the full build has.

A dated table or column the build lacks is a failure, not a skip; a table the sample leaves empty
is named, since it proves nothing. Exits 1 on any failure.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DBT = ROOT / "dbt"

# Each dated table and the column that says when its row was known.
DATED: tuple[tuple[str, str], ...] = (
    ("silver.team_game_box", "game_date"),
    ("silver.games", "game_date"),
    ("silver.espn_fantasy_market", "observed_date"),
    # each season's draft order, known the day before its first game however late it landed (#847)
    ("silver.espn_preseason_adp", "known_date"),
    ("silver.game_lines", "observed_date"),
    ("silver.standings", "observed_date"),
    ("silver.transactions", "transaction_date"),
    ("silver.rosters", "_ingest_date"),
    ("silver.starting_lineups", "game_date"),
    ("gold.fct_player_game", "game_date"),
    ("gold.fct_team_game", "game_date"),
    ("gold.fct_shot", "game_date"),
    ("gold.fct_event", "game_date"),
    ("gold.fct_player_tracking", "game_date"),
    ("gold.fct_player_game_stint", "game_date"),
    ("gold.fct_player_game_floor_time", "game_date"),
    ("gold.fct_player_game_inactive", "game_date"),
    ("gold.fct_game_official", "game_date"),
    ("gold.fct_transaction", "transaction_date"),
    ("gold.fct_player_prop", "snapshot_at"),
    ("gold.int_player_game_value", "game_date"),
    ("gold.mart_player_rolling", "game_date"),
    # a player's week sums fct_player_game's games, so no week starts on or after the date
    ("gold.fct_player_week", "week_start"),
    ("gold.fct_official_listing", "game_date"),
    ("gold.fct_injury_spell", "start_date"),
    ("gold.fct_injury_spell", "return_date"),
    ("gold.fct_absence_spell", "start_date"),
    ("gold.fct_absence_spell", "return_date"),
    # who takes a player's minutes: the latest team game each row counts
    ("gold.mart_minutes_redistribution", "last_game_date"),
    # the news' claims, cut by the day the source said them, not the day they were extracted
    ("silver.player_claims", "published_date"),
    ("gold.fct_player_claim", "published_date"),
    # the outlets' feed items, cut by the day they were published (never later than first seen)
    ("silver.rss_feed_items", "published_date"),
    ("gold.fct_player_rss_item", "published_date"),
    # the YouTube channels' videos and transcript chunks, cut by the day the video was published
    ("silver.youtube_videos", "published_date"),
    ("silver.youtube_transcripts", "published_date"),
    ("gold.fct_player_youtube_item", "published_date"),
)
# The injury feeds, cut at the morning of the date (#1140, ADR 0018's addendum): a row may carry
# the date itself, never a later one, and an official report must be published before the cut.
MORNING: tuple[tuple[str, str], ...] = (
    ("silver.official_injury_report", "published_at_et"),
    ("silver.injuries", "report_date"),
    ("silver.injury_status_history", "status_to"),
    ("gold.fct_availability", "report_date"),
)
# The instant each morning-cut table records, checked against the cut itself.
MORNING_INSTANTS: tuple[tuple[str, str], ...] = (("silver.official_injury_report", "published_at"),)
# the morning cut, as dbt/macros/point_in_time.sql states it: 12:00 UTC on the date
MORNING_CUT_UTC = "12:00:00"
# Records of games, cut by the day they were played: everything before the date must survive.
EVENTS: frozenset[str] = frozenset(
    {
        "silver.team_game_box",
        "silver.games",
        "gold.fct_player_game",
        "gold.fct_player_week",
        "gold.fct_team_game",
        "gold.fct_shot",
        "gold.fct_event",
        "gold.fct_player_tracking",
        "gold.fct_player_game_stint",
        "gold.fct_player_game_floor_time",
        "gold.fct_player_game_inactive",
        "gold.fct_game_official",
        "gold.int_player_game_value",
        "gold.mart_player_rolling",
    }
)
# Sources that keep only their newest file hold nothing about an earlier day.
EMPTY: tuple[str, ...] = ("gold.fct_waiver_trend",)
# Reference data no build cuts (ADR 0018), however late it landed: a birth date is fixed before a
# player's first game (#918). A point-in-time build keeps every row the full build has.
REFERENCE: tuple[str, ...] = ("silver.player_birth_dates",)


def _columns(con: duckdb.DuckDBPyConnection, table: str) -> set[str]:
    schema, name = table.split(".")
    rows = con.execute(
        "select column_name from information_schema.columns"
        " where table_schema = ? and table_name = ?",
        [schema, name],
    ).fetchall()
    return {r[0] for r in rows}


def _count(con: duckdb.DuckDBPyConnection, sql: str, params: list[object] | None = None) -> int:
    row = con.execute(sql, params or []).fetchone()
    return int(row[0]) if row else 0


def leaks(con: duckdb.DuckDBPyConnection, as_of: date) -> list[str]:
    """Every dated row on or after ``as_of``, every non-empty newest-only source, and every
    dated table or column the build lacks."""
    found: list[str] = []
    for table, col in DATED:
        if col not in _columns(con, table):
            found.append(f"{table}.{col}: missing from the build")
            continue
        n = _count(con, f"select count(*) from {table} where cast({col} as date) >= ?", [as_of])
        if n:
            found.append(f"{table}: {n} rows with {col} on or after {as_of}")
    for table, col in MORNING:
        if col not in _columns(con, table):
            found.append(f"{table}.{col}: missing from the build")
            continue
        n = _count(con, f"select count(*) from {table} where cast({col} as date) > ?", [as_of])
        if n:
            found.append(f"{table}: {n} rows with {col} after {as_of}")
    cut = f"{as_of.isoformat()} {MORNING_CUT_UTC}+00:00"
    for table, col in MORNING_INSTANTS:
        if col not in _columns(con, table):
            found.append(f"{table}.{col}: missing from the build")
            continue
        sql = f"select count(*) from {table} where {col} >= cast(? as timestamptz)"
        if n := _count(con, sql, [cut]):
            found.append(f"{table}: {n} rows with {col} at or after the morning cut {cut}")
    for table in EMPTY:
        if not _columns(con, table):
            found.append(f"{table}: missing from the build")
        elif n := _count(con, f"select count(*) from {table}"):
            found.append(f"{table}: {n} rows, but it keeps only its newest file")
    return found


def dropped(
    cut: duckdb.DuckDBPyConnection, full: duckdb.DuckDBPyConnection, as_of: date
) -> list[str]:
    """Event tables that lost rows from before ``as_of``: the cut reached too far back."""
    found: list[str] = []
    for table, col in DATED:
        if table not in EVENTS:
            continue
        sql = f"select count(*) from {table} where cast({col} as date) < ?"
        want, got = _count(full, sql, [as_of]), _count(cut, sql, [as_of])
        if got != want:
            found.append(f"{table}: {got} rows before {as_of}, the full build has {want}")
    return found


def cut_reference(cut: duckdb.DuckDBPyConnection, full: duckdb.DuckDBPyConnection) -> list[str]:
    """Reference tables that lost rows or are missing: the build cut what it must not."""
    found: list[str] = []
    for table in REFERENCE:
        if not _columns(cut, table):
            found.append(f"{table}: missing from the build")
            continue
        sql = f"select count(*) from {table}"
        want, got = _count(full, sql), _count(cut, sql)
        if got != want:
            found.append(f"{table}: {got} rows, the full build has {want}, but it is never cut")
    return found


def idle(full: duckdb.DuckDBPyConnection) -> list[str]:
    """Checked tables the sample leaves empty: they prove nothing either way."""
    return [
        t
        for t in dict.fromkeys([*(t for t, _ in (*DATED, *MORNING)), *REFERENCE])
        if _count(full, f"select count(*) from {t}") == 0
    ]


def _build(as_of: date, db: Path) -> str | None:
    env = {**os.environ, "DBT_DUCKDB_PATH": str(db), "DBT_PROFILES_DIR": "."}
    cmd = [
        "dbt", "build", "--target", "duckdb", "--full-refresh", "--exclude", "tag:quality",
        # the unit tests pin as_of and point_in_time for their own cases
        "--exclude-resource-type", "unit_test",
        "--vars", f"{{as_of: '{as_of.isoformat()}', point_in_time: true}}",
    ]  # fmt: skip
    run = subprocess.run(cmd, cwd=DBT, env=env, capture_output=True, text=True, check=False)
    if run.returncode != 0:
        tail = f"{run.stdout[-3000:]}\n{run.stderr[-1000:]}"
        return f"the point-in-time build as of {as_of} failed:\n{tail}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-db", default=str(DBT / "fantasyscout.duckdb"))
    args = parser.parse_args(argv)

    with duckdb.connect(args.sample_db, read_only=True) as full:
        span = full.execute(
            "select min(game_date), max(game_date) from gold.fct_player_game"
        ).fetchone()
        if not span or span[0] is None:
            print("the sample build has no games: nothing to check", file=sys.stderr)
            return 1
        first, after_last = span[0], span[1] + timedelta(days=1)
        problems: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            for as_of, keep in ((first, False), (after_last, True)):
                db = Path(tmp) / f"pit-{as_of.isoformat()}.duckdb"
                if err := _build(as_of, db):
                    problems.append(err)
                    continue
                with duckdb.connect(str(db), read_only=True) as cut:
                    problems += leaks(cut, as_of)
                    problems += cut_reference(cut, full)
                    if keep:
                        problems += dropped(cut, full, as_of)
        unexercised = idle(full)

    if problems:
        print("point-in-time check failed:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    print(
        f"point-in-time builds as of {first} and {after_last}: nothing from on or after the date,"
        f" every earlier game kept ({len({t for t, _ in (*DATED, *MORNING)})} tables checked)"
    )
    if unexercised:
        print("not exercised by the sample (no rows):", ", ".join(unexercised))
    return 0


if __name__ == "__main__":
    sys.exit(main())
