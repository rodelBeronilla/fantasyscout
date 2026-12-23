"""Record dbt results in ``ops.test_results`` and decide the publish gate.

    uv run python -m ops.results --engine duckdb --duckdb dbt/fantasyscout.duckdb
    uv run python -m ops.results --engine databricks   # origin, token, warehouse from env

Reads ``dbt/target/run_results.json`` and ``manifest.json`` after a build. Every test and
model outcome becomes a row (check, model, severity, status, failing rows, run id), so
quality history is queryable rather than buried in logs. The gate passes only when no
error-severity test failed and no model errored; warn-severity failures publish but are
reported. A blocked gate exits with status 2 so the workflow can raise an incident.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx

from export import source as source_mod
from ops.git import git_sha

Engine = Literal["duckdb", "databricks"]

TEST_RESULTS_DDL = """
create table if not exists {schema}.test_results (
    run_id string, run_at timestamp, engine string, git_sha string, invocation_id string,
    node_id string, check_name string, resource_type string, model string, severity string,
    status string, failures bigint, execution_time double, message string
)
"""
PUBLISH_GATE_DDL = """
create table if not exists {schema}.publish_gate (
    run_id string, run_at timestamp, engine string, git_sha string, passed boolean,
    error_failures bigint, warn_failures bigint, model_errors bigint, reason string
)
"""


@dataclass(frozen=True)
class ResultRow:
    run_id: str
    run_at: datetime
    engine: str
    git_sha: str
    invocation_id: str
    node_id: str
    check_name: str
    resource_type: str
    model: str
    severity: str
    status: str
    failures: int
    execution_time: float
    message: str

    @property
    def is_test(self) -> bool:
        return self.resource_type == "test"


@dataclass(frozen=True)
class Gate:
    passed: bool
    error_failures: int
    warn_failures: int
    model_errors: int
    reason: str


def load_rows(target_dir: Path, *, engine: str, git_sha: str, run_at: datetime) -> list[ResultRow]:
    run_results = json.loads((target_dir / "run_results.json").read_text(encoding="utf-8"))
    manifest = json.loads((target_dir / "manifest.json").read_text(encoding="utf-8"))
    nodes = manifest["nodes"]
    invocation_id = run_results["metadata"]["invocation_id"]
    run_id = invocation_id[:12]
    rows: list[ResultRow] = []
    for result in run_results["results"]:
        node = nodes.get(result["unique_id"], {})
        resource_type = node.get("resource_type", result["unique_id"].split(".")[0])
        if resource_type == "test":
            severity = str(node.get("config", {}).get("severity", "error")).lower()
            depends_on = node.get("depends_on", {}).get("nodes", [])
            tested = [n.split(".")[-1] for n in depends_on if n.startswith("model.")]
            model = ", ".join(tested) or "(none)"
        else:
            severity = "error"
            model = node.get("name", result["unique_id"])
        rows.append(
            ResultRow(
                run_id=run_id,
                run_at=run_at,
                engine=engine,
                git_sha=git_sha,
                invocation_id=invocation_id,
                node_id=result["unique_id"],
                check_name=node.get("name", result["unique_id"]),
                resource_type=resource_type,
                model=model,
                severity=severity,
                status=result["status"],
                failures=int(result.get("failures") or 0),
                execution_time=float(result.get("execution_time") or 0.0),
                message=(result.get("message") or "")[:1000],
            )
        )
    return rows


def merge_rows(*groups: list[ResultRow]) -> list[ResultRow]:
    """Rows from several dbt runs as one gate: the later run's result wins for a node seen twice.

    A selected build (``dbt build --select ...``) runs only the chosen nodes, so its results alone
    would pass a gate that never looked at the rest of the lakehouse. The workflow follows it with
    ``dbt test --select tag:quality`` into a second target directory, and the gate reads both.

    Every merged row carries the first run's id (#399): the gate is recorded under that id, and
    Data Health reads the checks of the latest gate's run, so a quality row left under the second
    run's id would drop out of it. Each row keeps its own invocation_id.
    """
    run_id = next((row.run_id for group in groups for row in group), None)
    merged: dict[str, ResultRow] = {}
    for group in groups:
        for row in group:
            merged[row.node_id] = replace(row, run_id=run_id) if run_id else row
    return list(merged.values())


def decide(rows: list[ResultRow], selected: str | None = None) -> Gate:
    error_failures = sum(
        1 for r in rows if r.is_test and r.status == "fail" and r.severity == "error"
    )
    warn_failures = sum(
        1
        for r in rows
        # an error-severity check under its error_if threshold also ends as a warn
        if r.is_test and (r.status == "warn" or (r.status == "fail" and r.severity == "warn"))
    )
    model_errors = sum(1 for r in rows if not r.is_test and r.status == "error")
    test_errors = sum(1 for r in rows if r.is_test and r.status == "error")
    passed = error_failures == 0 and model_errors == 0 and test_errors == 0
    if passed:
        reason = f"all error-severity checks passed; {warn_failures} check(s) flagged as warnings"
    else:
        # A check that errored blocks whatever its severity (it could not say whether the data is
        # sound), so it is named here too, marked as errored: a warn-severity check with a SQL
        # mistake used to block the gate with an empty reason (#395).
        blocking = [
            f"{r.check_name} (errored)" if r.status == "error" else r.check_name
            for r in rows
            if (r.is_test and r.status == "error")
            or (r.is_test and r.status == "fail" and r.severity == "error")
            or (not r.is_test and r.status == "error")
        ]
        reason = "blocked by: " + ", ".join(blocking[:10]) + (" ..." if len(blocking) > 10 else "")
    if selected:
        # Recorded so a later reader knows this gate judged a partial build plus the quality checks.
        reason = f"selected build ({selected}); {reason}"
    return Gate(passed, error_failures, warn_failures, model_errors + test_errors, reason)


def _sql_literal(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, datetime):
        return f"timestamp '{value.strftime('%Y-%m-%d %H:%M:%S')}'"
    text = str(value).replace("\\", "\\\\").replace("'", "''")
    return f"'{text}'"


def insert_statements(
    schema: str,
    rows: list[ResultRow],
    gate: Gate,
    *,
    run_id: str,
    run_at: datetime,
    engine: str,
    git_sha: str,
) -> list[str]:
    statements = [TEST_RESULTS_DDL.format(schema=schema), PUBLISH_GATE_DDL.format(schema=schema)]
    if rows:
        values = ",\n".join(
            "(" + ", ".join(_sql_literal(v) for v in asdict(r).values()) + ")" for r in rows
        )
        statements.append(f"insert into {schema}.test_results values\n{values}")
    gate_fields = (
        run_id,
        run_at,
        engine,
        git_sha,
        gate.passed,
        gate.error_failures,
        gate.warn_failures,
        gate.model_errors,
        gate.reason,
    )
    gate_values = ", ".join(_sql_literal(v) for v in gate_fields)
    statements.append(f"insert into {schema}.publish_gate values ({gate_values})")
    return statements


def write_duckdb(path: Path, statements: list[str]) -> None:
    import duckdb  # local engine only

    con = duckdb.connect(str(path))
    try:
        con.execute("create schema if not exists ops")
        for statement in statements:
            con.execute(statement.replace(" string", " varchar"))
    finally:
        con.close()


# The warehouse's transient refusals and the retry schedule are the export's (export/source.py):
# one rule for every statement the pipeline submits (#402).
SUBMISSION_PAUSES = source_mod.SUBMISSION_PAUSES
TRANSIENT_SUBMISSION = source_mod.TRANSIENT_SUBMISSION
_transient = source_mod.is_transient


def _run_statement(
    client: httpx.Client,
    *,
    warehouse_id: str,
    catalog: str,
    statement: str,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    """Submit one statement to the SQL Statement Execution API and wait until it finishes."""
    payload = {
        "warehouse_id": warehouse_id,
        "catalog": catalog,
        "statement": statement,
        "wait_timeout": "30s",
        "format": "JSON_ARRAY",
        "disposition": "INLINE",
    }
    response = source_mod.submit_with_retry(
        lambda: client.post("/api/2.0/sql/statements", json=payload), sleep
    )
    if response.status_code != 200:
        msg = f"statement submission failed: HTTP {response.status_code} {response.text[:500]}"
        raise RuntimeError(msg)
    body: dict[str, object] = response.json()
    status = body.get("status")
    state = status.get("state") if isinstance(status, dict) else None
    statement_id = body["statement_id"]
    while state in ("PENDING", "RUNNING"):
        time.sleep(2)
        body = client.get(f"/api/2.0/sql/statements/{statement_id}").json()
        status = body.get("status")
        state = status.get("state") if isinstance(status, dict) else None
    if state != "SUCCEEDED":
        error = ""
        if isinstance(status, dict):
            error = str(status.get("error", {}).get("message", ""))[:300]
        msg = f"statement failed ({state}): {error}"
        raise RuntimeError(msg)
    return body


def _databricks_client(origin: str, token: str) -> httpx.Client:
    return httpx.Client(base_url=origin, headers={"Authorization": f"Bearer {token}"}, timeout=60)


def write_databricks(
    statements: list[str], *, origin: str, token: str, warehouse_id: str, catalog: str
) -> None:
    """Run each statement through the SQL Statement Execution API and wait for it."""
    if not warehouse_id:
        msg = "warehouse_id is empty; the workflow must export DBT_DATABRICKS_WAREHOUSE_ID"
        raise RuntimeError(msg)
    client = _databricks_client(origin, token)
    for statement in statements:
        _run_statement(client, warehouse_id=warehouse_id, catalog=catalog, statement=statement)


# ---- samples of failing rows ---------------------------------------------------------
Sample = tuple[ResultRow, str]


def _compiled_file(target_dir: Path, name: str) -> str | None:
    """The query dbt compiled under ``compiled/``, for a dbt that leaves it out of run_results."""
    for path in sorted((target_dir / "compiled").glob(f"**/{name}.sql")):
        text = path.read_text(encoding="utf-8").strip()
        if text:
            return text
    return None


def failure_samples(target_dirs: list[Path], rows: list[ResultRow]) -> list[Sample]:
    """(row, compiled SQL) for every failed or warned test whose compiled query dbt kept.

    The query comes from run_results.json, else from the file dbt compiled under the target
    directory (newer dbt versions do not repeat it in run_results).
    """
    code: dict[str, object] = {}
    for target_dir in target_dirs:
        run_results = json.loads((target_dir / "run_results.json").read_text(encoding="utf-8"))
        for r in run_results["results"]:
            if r.get("compiled_code"):
                code[r["unique_id"]] = r["compiled_code"]
    samples: list[Sample] = []
    for r in rows:
        if not (r.is_test and r.status in ("fail", "warn")):
            continue
        sql = code.get(r.node_id)
        if not sql:
            sql = next(filter(None, (_compiled_file(d, r.check_name) for d in target_dirs)), None)
        if sql:
            samples.append((r, str(sql)))
        else:
            print(
                f"  (no compiled query kept for {r.check_name}: its failing rows cannot be shown)"
            )
    # Tests that block the gate print last: the incident comment carries the log's tail, and the
    # rows that held the publish must not scroll off behind warn samples.
    samples.sort(key=lambda s: s[0].severity == "error" and s[0].status == "fail")
    return samples


def _print_sample(row: ResultRow, columns: list[str], data: list[list[object]], limit: int) -> None:
    print(f"  sample of {row.check_name} ({min(len(data), limit)} of {row.failures} rows):")
    print("    " + " | ".join(columns))
    for record in data[:limit]:
        print("    " + " | ".join("" if v is None else str(v) for v in record))


def sample_duckdb(path: Path, samples: list[Sample], *, limit: int) -> None:
    import duckdb  # local engine only

    con = duckdb.connect(str(path), read_only=True)
    try:
        for row, code in samples:
            rel = con.sql(f"select * from ({code}) as failing limit {limit}")
            _print_sample(row, list(rel.columns), [list(r) for r in rel.fetchall()], limit)
    finally:
        con.close()


def sample_databricks(
    samples: list[Sample], *, origin: str, token: str, warehouse_id: str, catalog: str, limit: int
) -> None:
    client = _databricks_client(origin, token)
    for row, code in samples:
        statement = f"select * from ({code}) as failing limit {limit}"
        body = _run_statement(
            client, warehouse_id=warehouse_id, catalog=catalog, statement=statement
        )
        manifest = body.get("manifest")
        schema = manifest.get("schema", {}) if isinstance(manifest, dict) else {}
        columns = [str(c["name"]) for c in schema.get("columns", [])]
        result = body.get("result")
        data = result.get("data_array", []) if isinstance(result, dict) else []
        _print_sample(row, columns, data, limit)


def print_failure_samples(args: argparse.Namespace, rows: list[ResultRow]) -> None:
    """Best effort: a sampling problem must never hide the gate decision."""
    if not args.sample_failures:
        return
    try:
        samples = failure_samples(args.target_dirs, rows)
        if not samples:
            return
        if args.engine == "duckdb":
            sample_duckdb(args.duckdb, samples, limit=args.sample_failures)
        else:
            origin = os.environ.get("DATABRICKS_ORIGIN", "")
            token = os.environ.get("DATABRICKS_TOKEN", "")
            warehouse_id = os.environ.get("DATABRICKS_WAREHOUSE_ID", "")
            if not (origin and token and warehouse_id):
                print("  (failing-row samples skipped: Databricks connection not configured)")
                return
            sample_databricks(
                samples,
                origin=origin,
                token=token,
                warehouse_id=warehouse_id,
                catalog=args.catalog,
                limit=args.sample_failures,
            )
    except Exception as exc:
        print(f"  (failing-row samples unavailable: {type(exc).__name__}: {str(exc)[:200]})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record dbt results and decide the publish gate.")
    parser.add_argument("--engine", choices=("duckdb", "databricks"), required=True)
    parser.add_argument(
        "--target-dir",
        type=Path,
        action="append",
        help="a dbt target directory; repeat to merge several runs (default dbt/target)",
    )
    parser.add_argument(
        "--selected",
        default="",
        help="the dbt selector the build ran with, recorded in the gate's reason",
    )
    parser.add_argument("--duckdb", type=Path, default=Path("dbt/fantasyscout.duckdb"))
    parser.add_argument("--schema", default="ops")
    parser.add_argument("--catalog", default="fantasyscout")
    parser.add_argument(
        "--dry-run", action="store_true", help="print the gate decision, write nothing"
    )
    parser.add_argument(
        "--sample-failures",
        type=int,
        default=20,
        metavar="N",
        help="print up to N failing rows of every failed check (0 disables)",
    )
    args = parser.parse_args(argv)

    run_at = datetime.now(UTC).replace(tzinfo=None)
    sha = git_sha()[:12]
    target_dirs = [d for d in (args.target_dir or [Path("dbt/target")]) if d.exists()]
    args.target_dirs = target_dirs
    rows = merge_rows(
        *(load_rows(d, engine=args.engine, git_sha=sha, run_at=run_at) for d in target_dirs)
    )
    gate = decide(rows, selected=args.selected.strip() or None)
    run_id = rows[0].run_id if rows else "no-results"  # one id for every row (merge_rows)
    verdict = "PASSED" if gate.passed else "BLOCKED"
    print(f"results: {len(rows)} rows; gate {verdict}: {gate.reason}")
    for r in rows:
        if r.is_test and r.status in ("fail", "warn", "error"):
            print(f"  {r.severity:5} {r.status:5} {r.check_name} ({r.model}) rows={r.failures}")
    # an errored model or test says why, so the incident carries the cause, not only the verdict
    for r in rows:
        if r.status == "error":
            what = f"{r.check_name} ({r.model})" if r.is_test else r.model
            message = " ".join((r.message or "").split())[:300] or "(no message)"
            print(f"  ERROR {what}: {message}")
    print_failure_samples(args, rows)
    if not args.dry_run:
        statements = insert_statements(
            args.schema,
            rows,
            gate,
            run_id=run_id,
            run_at=run_at,
            engine=args.engine,
            git_sha=sha,
        )
        if args.engine == "duckdb":
            write_duckdb(args.duckdb, statements)
        else:
            write_databricks(
                statements,
                origin=os.environ["DATABRICKS_ORIGIN"],
                token=os.environ["DATABRICKS_TOKEN"],
                warehouse_id=os.environ["DATABRICKS_WAREHOUSE_ID"],
                catalog=args.catalog,
            )
        print(f"recorded to {args.schema}.test_results and {args.schema}.publish_gate")
    return 0 if gate.passed else 2


if __name__ == "__main__":
    sys.exit(main())
