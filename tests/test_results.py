from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from ops.results import (
    Gate,
    ResultRow,
    _sql_literal,
    decide,
    insert_statements,
    load_rows,
    main,
    merge_rows,
    write_duckdb,
)

RUN_AT = datetime(2026, 10, 27, 9, 30)


def write_artifacts(
    target: Path,
    results: list[dict[str, object]],
    nodes: dict[str, dict[str, object]],
    *,
    invocation_id: str = "abcdef123456-7890",
) -> None:
    target.mkdir(parents=True, exist_ok=True)
    (target / "run_results.json").write_text(
        json.dumps({"metadata": {"invocation_id": invocation_id}, "results": results}),
        encoding="utf-8",
    )
    (target / "manifest.json").write_text(json.dumps({"nodes": nodes}), encoding="utf-8")


def artifacts(tmp_path: Path, *, closure_status: str = "pass", chaos: bool = False) -> Path:
    nodes: dict[str, dict[str, object]] = {
        "model.fantasyscout.fct_player_game": {"resource_type": "model", "name": "fct_player_game"},
        "test.fantasyscout.assert_box_closure.1": {
            "resource_type": "test",
            "name": "assert_box_closure",
            "config": {"severity": "error"},
            "depends_on": {
                "nodes": ["model.fantasyscout.fct_player_game", "model.fantasyscout.fct_team_game"]
            },
        },
        "test.fantasyscout.warn_minutes_closure.2": {
            "resource_type": "test",
            "name": "warn_minutes_closure",
            "config": {"severity": "warn"},
            "depends_on": {"nodes": ["model.fantasyscout.fct_player_game"]},
        },
        "test.fantasyscout.chaos_deliberate_failure.3": {
            "resource_type": "test",
            "name": "chaos_deliberate_failure",
            "config": {"severity": "error"},
            "depends_on": {"nodes": []},
        },
    }
    results: list[dict[str, object]] = [
        {
            "unique_id": "model.fantasyscout.fct_player_game",
            "status": "success",
            "execution_time": 1.5,
        },
        {
            "unique_id": "test.fantasyscout.assert_box_closure.1",
            "status": closure_status,
            "failures": 24 if closure_status == "fail" else 0,
        },
        {
            "unique_id": "test.fantasyscout.warn_minutes_closure.2",
            "status": "warn",
            "failures": 3,
            "message": "Got 3 results",
        },
    ]
    if chaos:
        results.append(
            {
                "unique_id": "test.fantasyscout.chaos_deliberate_failure.3",
                "status": "fail",
                "failures": 1,
            }
        )
    write_artifacts(tmp_path / "target", results, nodes)
    return tmp_path / "target"


def test_rows_carry_severity_and_tested_models(tmp_path: Path) -> None:
    rows = load_rows(artifacts(tmp_path), engine="duckdb", git_sha="abc", run_at=RUN_AT)
    by_name = {r.check_name: r for r in rows}
    assert by_name["assert_box_closure"].severity == "error"
    assert by_name["assert_box_closure"].model == "fct_player_game, fct_team_game"
    assert by_name["warn_minutes_closure"].severity == "warn"
    assert by_name["warn_minutes_closure"].failures == 3
    assert by_name["fct_player_game"].resource_type == "model"
    assert all(r.run_id == "abcdef123456" for r in rows)


def test_gate_passes_with_warns_only(tmp_path: Path) -> None:
    gate = decide(load_rows(artifacts(tmp_path), engine="duckdb", git_sha="abc", run_at=RUN_AT))
    assert gate == Gate(
        True, 0, 1, 0, "all error-severity checks passed; 1 check(s) flagged as warnings"
    )


def test_an_error_check_under_its_threshold_warns_and_publishes(tmp_path: Path) -> None:
    """dbt ends an error-severity check as a warn while it is under its error_if (#1182)."""
    target = artifacts(tmp_path, closure_status="warn")
    gate = decide(load_rows(target, engine="duckdb", git_sha="abc", run_at=RUN_AT))
    assert gate.passed and gate.error_failures == 0 and gate.warn_failures == 2


def test_gate_blocks_on_error_severity_failure(tmp_path: Path) -> None:
    gate = decide(
        load_rows(
            artifacts(tmp_path, closure_status="fail"),
            engine="duckdb",
            git_sha="abc",
            run_at=RUN_AT,
        )
    )
    assert not gate.passed and gate.error_failures == 1
    assert gate.reason == "blocked by: assert_box_closure"


def test_a_warn_check_that_errors_blocks_and_is_named(tmp_path: Path) -> None:
    """#395: an errored check could not judge the data, so it blocks, and the reason says which."""
    target = tmp_path / "errored"
    write_artifacts(
        target,
        [
            {"unique_id": "test.fantasyscout.assert_box_closure.1", "status": "pass"},
            {"unique_id": "test.fantasyscout.warn_new_check.2", "status": "error"},
        ],
        {
            "test.fantasyscout.assert_box_closure.1": {
                "resource_type": "test",
                "name": "assert_box_closure",
                "config": {"severity": "error"},
                "depends_on": {"nodes": []},
            },
            "test.fantasyscout.warn_new_check.2": {
                "resource_type": "test",
                "name": "warn_new_check",
                "config": {"severity": "warn"},
                "depends_on": {"nodes": []},
            },
        },
    )
    gate = decide(load_rows(target, engine="duckdb", git_sha="abc", run_at=RUN_AT))
    assert not gate.passed
    assert gate.reason == "blocked by: warn_new_check (errored)"


def test_gate_blocks_on_chaos_and_names_it(tmp_path: Path) -> None:
    gate = decide(
        load_rows(artifacts(tmp_path, chaos=True), engine="duckdb", git_sha="abc", run_at=RUN_AT)
    )
    assert not gate.passed and "chaos_deliberate_failure" in gate.reason


def test_a_selected_build_is_judged_with_the_quality_checks_and_says_so(tmp_path: Path) -> None:
    # The selected build itself passed; the separate quality run found the completeness check red.
    selected = artifacts(tmp_path / "selected")
    quality = tmp_path / "quality"
    write_artifacts(
        quality,
        [
            {"unique_id": "test.fantasyscout.assert_box_closure.1", "status": "pass"},
            {
                "unique_id": "test.fantasyscout.assert_completeness.2",
                "status": "fail",
                "failures": 3,
            },
        ],
        {
            "test.fantasyscout.assert_box_closure.1": {
                "resource_type": "test",
                "name": "assert_box_closure",
                "config": {"severity": "error"},
                "depends_on": {"nodes": ["model.fantasyscout.fct_player_game"]},
            },
            "test.fantasyscout.assert_completeness.2": {
                "resource_type": "test",
                "name": "assert_completeness",
                "config": {"severity": "error"},
                "depends_on": {"nodes": ["model.fantasyscout.fct_player_game"]},
            },
        },
        invocation_id="0123456789ab-cdef",
    )

    def load(d: Path) -> list[ResultRow]:
        return load_rows(d, engine="duckdb", git_sha="abc", run_at=RUN_AT)

    rows = merge_rows(load(selected), load(quality))
    # One row per node: the closure check appears once even though both runs reported it.
    assert [r.node_id for r in rows].count("test.fantasyscout.assert_box_closure.1") == 1
    # Every row is filed under the selected build's run id, which the gate is recorded under and
    # Data Health reads the checks by (#399); the quality rows keep their own invocation id.
    assert {r.run_id for r in rows} == {"abcdef123456"}
    completeness = next(r for r in rows if r.check_name == "assert_completeness")
    assert completeness.invocation_id == "0123456789ab-cdef"
    gate = decide(rows, selected="+mart_board")
    assert not gate.passed
    assert gate.reason.startswith("selected build (+mart_board); blocked by: assert_completeness")
    # The selected run alone would have passed: that is the hole the merge closes.
    assert decide(load(selected)).passed


def test_main_merges_target_dirs_and_skips_a_missing_one(tmp_path: Path) -> None:
    target = artifacts(tmp_path, closure_status="fail")
    code = main(
        [
            "--engine",
            "duckdb",
            "--target-dir",
            str(target),
            "--target-dir",
            str(tmp_path / "absent"),
            "--selected",
            "fct_player_game",
            "--dry-run",
        ]
    )
    assert code == 2


def test_sql_literals_are_safe() -> None:
    assert _sql_literal(None) == "null"
    assert _sql_literal(True) == "true"
    assert _sql_literal(3) == "3"
    assert _sql_literal("it's 'quoted'") == "'it''s ''quoted'''"
    assert _sql_literal(RUN_AT) == "timestamp '2026-10-27 09:30:00'"


def test_duckdb_writer_creates_tables_and_rows(tmp_path: Path) -> None:
    rows = load_rows(
        artifacts(tmp_path, closure_status="fail"), engine="duckdb", git_sha="abc", run_at=RUN_AT
    )
    gate = decide(rows)
    statements = insert_statements(
        "ops", rows, gate, run_id="abcdef123456", run_at=RUN_AT, engine="duckdb", git_sha="abc"
    )
    db = tmp_path / "t.duckdb"
    write_duckdb(db, statements)
    write_duckdb(db, statements)  # idempotent DDL, append rows
    con = duckdb.connect(str(db), read_only=True)
    assert con.sql("select count(*) from ops.test_results").fetchall()[0][0] == 6
    assert con.sql("select passed, error_failures from ops.publish_gate").fetchall() == [
        (False, 1),
        (False, 1),
    ]
    con.close()


def test_main_exit_codes(tmp_path: Path) -> None:
    target = artifacts(tmp_path)
    assert main(["--engine", "duckdb", "--target-dir", str(target), "--dry-run"]) == 0
    target = artifacts(tmp_path / "blocked", chaos=True)
    assert main(["--engine", "duckdb", "--target-dir", str(target), "--dry-run"]) == 2


def test_databricks_writer_refuses_an_empty_warehouse_and_reports_the_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    import ops.results as results_mod

    with pytest.raises(RuntimeError, match="warehouse_id is empty"):
        results_mod.write_databricks(
            ["select 1"], origin="https://x", token="t", warehouse_id="", catalog="c"
        )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"message": "Invalid warehouse id"})

    original = httpx.Client
    monkeypatch.setattr(
        "ops.results.httpx.Client",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    with pytest.raises(RuntimeError, match=r"HTTP 400 .*Invalid warehouse id"):
        results_mod.write_databricks(
            ["select 1"], origin="https://x", token="t", warehouse_id="w", catalog="c"
        )


def test_failing_rows_are_sampled_on_duckdb(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import duckdb

    from ops.results import main

    db = tmp_path / "t.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table games as select 'wnba' as league, '1022600001' as game_id")
    con.close()
    nodes: dict[str, dict[str, object]] = {
        "test.fantasyscout.assert_completeness.9": {
            "resource_type": "test",
            "name": "assert_completeness",
            "config": {"severity": "error"},
            "depends_on": {"nodes": []},
        },
    }
    results: list[dict[str, object]] = [
        {
            "unique_id": "test.fantasyscout.assert_completeness.9",
            "status": "fail",
            "failures": 1,
            "execution_time": 0.1,
            "message": "Got 1 result",
            "compiled_code": "select league, game_id from games",
        }
    ]
    write_artifacts(tmp_path / "target", results, nodes)
    code = main(
        [
            "--engine",
            "duckdb",
            "--duckdb",
            str(db),
            "--target-dir",
            str(tmp_path / "target"),
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "sample of assert_completeness (1 of 1 rows):" in out
    assert "league | game_id" in out
    assert "wnba | 1022600001" in out


def test_a_blocked_box_closure_names_the_row_from_the_compiled_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """run_results without compiled_code: the query is read from target/compiled (DuckDB road)."""
    import duckdb

    from ops.results import main

    db = tmp_path / "t.duckdb"
    con = duckdb.connect(str(db))
    con.execute(
        "create table failing as select 'nba_0022600123_1610612738' as team_game_key, "
        "'points: team 110, players 108' as differs, 110 as team_points, 108 as player_points"
    )
    con.close()
    nodes: dict[str, dict[str, object]] = {
        "test.fantasyscout.assert_box_closure.1": {
            "resource_type": "test",
            "name": "assert_box_closure",
            "config": {"severity": "error"},
            "depends_on": {"nodes": []},
        },
        "test.fantasyscout.assert_other.2": {
            "resource_type": "test",
            "name": "assert_other",
            "config": {"severity": "warn"},
            "depends_on": {"nodes": []},
        },
    }
    results: list[dict[str, object]] = [
        {"unique_id": "test.fantasyscout.assert_box_closure.1", "status": "fail", "failures": 1},
        {"unique_id": "test.fantasyscout.assert_other.2", "status": "warn", "failures": 2},
    ]
    write_artifacts(tmp_path / "target", results, nodes)
    compiled = tmp_path / "target" / "compiled" / "fantasyscout" / "tests"
    compiled.mkdir(parents=True)
    (compiled / "assert_box_closure.sql").write_text("select * from failing", encoding="utf-8")
    code = main(
        [
            "--engine",
            "duckdb",
            "--duckdb",
            str(db),
            "--target-dir",
            str(tmp_path / "target"),
            "--dry-run",
        ]
    )
    out = capsys.readouterr().out
    assert code == 2
    assert "gate BLOCKED: blocked by: assert_box_closure" in out
    assert "sample of assert_box_closure (1 of 1 rows):" in out
    assert "nba_0022600123_1610612738 | points: team 110, players 108 | 110 | 108" in out
    assert "no compiled query kept for assert_other" in out


def test_the_blocking_rows_print_last_so_the_incident_tail_keeps_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The incident comment carries the last 80 log lines: warn samples must not push them out."""
    import duckdb

    from ops.results import main

    db = tmp_path / "t.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table failing as select 'GAME_BLOCKING' as game_id, 110 as team_points")
    con.execute("create table noisy as select range as game_id from range(40)")
    con.close()
    nodes: dict[str, dict[str, object]] = {}
    results: list[dict[str, object]] = []
    names = ["assert_box_closure"] + [f"assert_warn_{i}" for i in range(5)]
    for i, name in enumerate(names):
        uid = f"test.fantasyscout.{name}.{i}"
        severity = "error" if i == 0 else "warn"
        nodes[uid] = {
            "resource_type": "test",
            "name": name,
            "config": {"severity": severity},
            "depends_on": {"nodes": []},
        }
        results.append({"unique_id": uid, "status": "fail" if i == 0 else "warn", "failures": 40})
    write_artifacts(tmp_path / "target", results, nodes)
    compiled = tmp_path / "target" / "compiled" / "fantasyscout" / "tests"
    compiled.mkdir(parents=True)
    for name in names:
        sql = "select * from failing" if name == "assert_box_closure" else "select * from noisy"
        (compiled / f"{name}.sql").write_text(sql, encoding="utf-8")
    code = main(
        [
            "--engine",
            "duckdb",
            "--duckdb",
            str(db),
            "--target-dir",
            str(tmp_path / "target"),
            "--dry-run",
        ]
    )
    lines = capsys.readouterr().out.splitlines()
    assert code == 2
    tail = "\n".join(lines[-80:])
    assert "sample of assert_box_closure" in tail
    assert "GAME_BLOCKING | 110" in tail
    last_warn = max(i for i, ln in enumerate(lines) if "sample of assert_warn_" in ln)
    first_block = next(i for i, ln in enumerate(lines) if "sample of assert_box_closure" in ln)
    assert first_block > last_warn
