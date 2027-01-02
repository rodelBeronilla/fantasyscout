"""Mirror the landed payloads of some league-seasons to a local directory (#769).

    uv run python -m ops.landing_sync --league nba --season 2022-23 --season 2023-24 --out landing

A point-in-time build runs on DuckDB only (ADR 0018), so the walk-forward harness builds from a
local copy of the landing volume. A checkpoint needs its season and the two before it (the
projection's three seasons), never the whole volume: this copies every payload under
``landing/<source>/<endpoint>/<league>/<season>/`` for the seasons named, skipping files already
present and the ingest's own ``_index.json`` bookkeeping. A landing of a later day gets a new path,
but a second one the same day replaces its file, so a copy older than its file is taken again.
It reads the volume through the Files API, so it uses no SQL warehouse time.

The fallback build (#989) mirrors the whole landing instead, to build on DuckDB when the warehouse
refuses: ``--season all`` takes every season folder each feed has, ``--ops`` adds the ingest's run
logs and the fallback's own build rows under ``landing/_ops/`` (which ``ops.ingest_log`` and
``ops.fetch_failures`` read), and ``--no-sidecars`` leaves out the ``.meta.json`` next to each
payload, which no model reads, halving the requests.

    uv run python -m ops.landing_sync --league nba --league wnba --season all --ops \
        --no-sidecars --out landing

Credentials come from the environment, as the ingest's do: ``DATABRICKS_HOST`` with either the
service principal's ``DATABRICKS_CLIENT_ID`` and ``DATABRICKS_CLIENT_SECRET`` or a
``DATABRICKS_TOKEN``.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Protocol

from ingest.store import VolumeBackend, credentials_from_env

LANDING = PurePosixPath("landing")
OPS = LANDING / "_ops"
SKIPPED_NAMES = frozenset({"_index.json"})
SIDECAR = ".meta.json"
ALL_SEASONS = "all"
# Rounds a failed read is retried in, and the first pause between them (doubling): #806.
ROUNDS = 5
FIRST_PAUSE = 30.0
# Folders listed at once: sixteen drew HTTP 429 from the Files API with another mirror running.
LIST_WORKERS = 4


class Source(Protocol):
    """What the sync reads: a folder's own entries, when a file was written, and its bytes."""

    def list_directory(self, directory: PurePosixPath) -> list[tuple[PurePosixPath, bool]]: ...

    def modified(self, path: PurePosixPath) -> float | None: ...

    def read_bytes(self, path: PurePosixPath) -> bytes | None: ...


@dataclass(frozen=True)
class SyncResult:
    copied: int
    present: int
    missing: int
    bytes_copied: int
    failed: list[str] = field(default_factory=list)


def plan(
    source: Source,
    leagues: Iterable[str],
    seasons: Iterable[str],
    *,
    ops: bool = False,
    sidecars: bool = True,
    workers: int = 1,
    sleep: Callable[[float], None] = time.sleep,
) -> list[PurePosixPath]:
    """Every payload under landing/<source>/<endpoint>/<league>/<season>/ for the given ones.

    A season of ``all`` takes every season folder the endpoint has for the league; ``ops`` adds
    every file under landing/_ops/; ``sidecars=False`` leaves out each payload's .meta.json.
    The folders are listed ``workers`` at a time: a listing is one request per folder and page, and
    the whole landing has thousands of date folders. A listing that fails is tried again in later
    rounds, as a copy is; one that still fails ends the plan, since a folder left out would look
    like data that is not there.
    """
    wanted = list(seasons)
    every = ALL_SEASONS in wanted
    named = list(leagues)

    def entries(folder: PurePosixPath) -> list[tuple[PurePosixPath, bool]]:
        for round_no in range(ROUNDS - 1):
            try:
                return source.list_directory(folder)
            except Exception:  # rate limited: wait, then ask again
                sleep(FIRST_PAUSE * 2**round_no)
        return source.list_directory(folder)

    def subdirs(folder: PurePosixPath) -> list[PurePosixPath]:
        return [p for p, is_dir in entries(folder) if is_dir and not p.name.startswith("_")]

    def seasons_of(scope: PurePosixPath) -> list[PurePosixPath]:
        return subdirs(scope) if every else [scope / season for season in wanted]

    out: list[PurePosixPath] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        endpoints = [e for feed in subdirs(LANDING) for e in subdirs(feed)]
        scopes = [endpoint / league for endpoint in endpoints for league in named]
        level = [folder for found in pool.map(seasons_of, scopes) for folder in found]
        if ops:
            level.append(OPS)
        while level:  # one level of folders at a time, so no worker waits on another
            deeper: list[PurePosixPath] = []
            for listed in pool.map(entries, level):
                deeper.extend(p for p, is_dir in listed if is_dir)
                out.extend(p for p, is_dir in listed if not is_dir and p.name not in SKIPPED_NAMES)
            level = deeper
    if not sidecars:
        out = [f for f in out if not f.name.endswith(SIDECAR)]
    return sorted(set(out))


def sync(
    source: Source,
    out: Path,
    files: Sequence[PurePosixPath],
    *,
    workers: int = 8,
    rounds: int = ROUNDS,
    sleep: Callable[[float], None] = time.sleep,
) -> SyncResult:
    """Copy the files not yet under ``out``, or replaced since they were copied.

    A file the source no longer has is counted missing.

    A read that fails (the Files API answers 429 when several mirrors run at once, #806) does not
    end the sync: the failed files are tried again in later rounds, after a pause that doubles
    each round, and only those still failing after the last round are reported.
    """

    def current(path: PurePosixPath) -> bool:
        try:
            held = out.joinpath(*path.parts).stat().st_mtime
        except FileNotFoundError:
            return False
        # (a hundredth of a second, as a disk may round the time)
        return held + 0.01 >= (source.modified(path) or 0)

    # Several at once: from a container to the host's disk each look takes milliseconds, and the
    # whole landing is 160,000 files.
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        present = list(pool.map(current, files))
    todo = [f for f, is_held in zip(files, present, strict=True) if not is_held]

    def copy(path: PurePosixPath) -> int | Exception | None:
        try:
            body = source.read_bytes(path)
        except Exception as exc:  # retried in the next round
            return exc
        if body is None:
            return None
        target = out.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        partial.write_bytes(body)
        if written := source.modified(path):
            # the source's own time, as listed: a file replaced while it was read is taken next time
            os.utime(partial, (written, written))
        partial.replace(target)  # a run killed mid-copy leaves no half-written payload
        return len(body)

    copied: list[int] = []
    missing = 0
    pending = list(todo)
    errors: list[str] = []
    for round_no in range(max(1, rounds)):
        if round_no:
            sleep(FIRST_PAUSE * 2 ** (round_no - 1))
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            results = list(pool.map(copy, pending))
        retry: list[PurePosixPath] = []
        errors = []
        for path, result in zip(pending, results, strict=True):
            if isinstance(result, Exception):
                retry.append(path)
                errors.append(f"{path}: {result}")
            elif result is None:
                missing += 1
            else:
                copied.append(result)
        pending = retry
        if not pending:
            break
    return SyncResult(
        copied=len(copied),
        present=len(files) - len(todo),
        missing=missing,
        bytes_copied=sum(copied),
        failed=errors,
    )


def _volume_from_env(env: dict[str, str]) -> VolumeBackend:
    host = env.get("DATABRICKS_HOST", "")
    auth = credentials_from_env(env)
    token = env.get("DATABRICKS_TOKEN", "")
    if not host or (auth is None and not token):
        msg = "set DATABRICKS_HOST and either DATABRICKS_CLIENT_ID/SECRET or DATABRICKS_TOKEN"
        raise SystemExit(msg)
    return VolumeBackend(host, token, auth=auth)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--league", action="append", required=True, choices=["nba", "wnba"])
    parser.add_argument(
        "--season", action="append", required=True, help="a season folder, or all for every one"
    )
    parser.add_argument("--ops", action="store_true", help="also the run logs under landing/_ops")
    parser.add_argument(
        "--no-sidecars", action="store_true", help="leave out each payload's .meta.json"
    )
    parser.add_argument("--out", type=Path, default=Path("landing_mirror"))
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)
    volume = _volume_from_env(dict(os.environ))
    try:
        started = time.monotonic()
        files = plan(
            volume,
            args.league,
            args.season,
            ops=args.ops,
            sidecars=not args.no_sidecars,
            workers=min(args.workers, LIST_WORKERS),
        )
        listed = time.monotonic()
        print(f"listed {len(files)} files in {listed - started:.0f} s", flush=True)
        result = sync(volume, args.out, files, workers=args.workers)
    finally:
        volume.close()
    print(f"copied in {time.monotonic() - listed:.0f} s")
    print(
        f"{len(files)} payloads for {', '.join(args.league)} {', '.join(args.season)}: "
        f"{result.copied} copied ({result.bytes_copied / 1e6:.1f} MB), {result.present} already "
        f"present, {result.missing} gone from the volume, {len(result.failed)} still failing"
    )
    for line in result.failed[:20]:
        print(f"  {line}", file=sys.stderr)
    return 1 if result.missing or result.failed else 0


if __name__ == "__main__":
    sys.exit(main())
