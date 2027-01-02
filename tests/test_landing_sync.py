"""The landing mirror copies the seasons asked for, once, never the ingest's index (#769)."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
from typing import ClassVar

import pytest

from ingest.store import LocalBackend
from ops.landing_sync import plan, sync


def _volume(root: Path) -> LocalBackend:
    files = {
        "landing/stats/playergamelogs/nba/2023-24/2024-04-15/regular.json": b'{"a": 1}',
        "landing/stats/playergamelogs/nba/2023-24/2024-04-15/regular.meta.json": b"{}",
        "landing/stats/playergamelogs/nba/2023-24/_index.json": b"{}",
        "landing/stats/playergamelogs/nba/2024-25/2025-04-14/regular.json": b'{"b": 2}',
        "landing/stats/playergamelogs/wnba/2024/2024-09-20/regular.json": b'{"c": 3}',
        "landing/espn/injuries/nba/2023-24/2024-03-01/league.json": b'{"d": 4}',
        "landing/_ops/ingest_log/2024-04-15/run.json": b"{}",
    }
    backend = LocalBackend(root)
    for path, body in files.items():
        backend.write_bytes(PurePosixPath(path), body)
    return backend


def test_the_plan_takes_the_seasons_asked_for_from_every_feed(tmp_path: Path) -> None:
    files = plan(_volume(tmp_path / "volume"), ["nba"], ["2023-24"])
    assert [f.as_posix() for f in files] == [
        "landing/espn/injuries/nba/2023-24/2024-03-01/league.json",
        "landing/stats/playergamelogs/nba/2023-24/2024-04-15/regular.json",
        "landing/stats/playergamelogs/nba/2023-24/2024-04-15/regular.meta.json",
    ]


def test_the_whole_landing_is_listed_the_same_whatever_the_workers(tmp_path: Path) -> None:
    volume = _volume(tmp_path / "volume")
    one = plan(volume, ["nba", "wnba"], ["all"], ops=True, sidecars=False)
    many = plan(volume, ["nba", "wnba"], ["all"], ops=True, sidecars=False, workers=8)
    assert one == many
    # every payload of both leagues and the run log; no index, no sidecar
    assert [f.name for f in many].count("regular.json") == 3 and len(many) == 5
    assert "landing/_ops/ingest_log/2024-04-15/run.json" in {f.as_posix() for f in many}


def test_a_rate_limited_listing_is_asked_again_and_never_left_out(tmp_path: Path) -> None:
    volume = _volume(tmp_path / "volume")
    whole = plan(volume, ["nba"], ["all"])

    class Limited(LocalBackend):
        refusals: ClassVar[dict[str, int]] = {}
        most = 2

        def list_directory(self, directory: PurePosixPath) -> list[tuple[PurePosixPath, bool]]:
            seen = self.refusals.get(directory.as_posix(), 0)
            if seen < self.most:
                self.refusals[directory.as_posix()] = seen + 1
                raise RuntimeError("HTTP 429")
            return super().list_directory(directory)

    pauses: list[float] = []
    limited = Limited(tmp_path / "volume")
    assert plan(limited, ["nba"], ["all"], workers=4, sleep=pauses.append) == whole
    assert set(pauses) == {30.0, 60.0}
    Limited.refusals, Limited.most = {}, 99
    with pytest.raises(RuntimeError, match="429"):
        plan(limited, ["nba"], ["all"], workers=4, sleep=pauses.append)


def test_a_sync_copies_once_and_counts_what_the_volume_lost(tmp_path: Path) -> None:
    volume = _volume(tmp_path / "volume")
    out = tmp_path / "mirror"
    files = plan(volume, ["nba"], ["2023-24", "2024-25"])
    first = sync(volume, out, files, workers=2)
    assert (first.copied, first.present, first.missing) == (4, 0, 0)
    assert (
        out / "landing/stats/playergamelogs/nba/2024-25/2025-04-14/regular.json"
    ).read_bytes() == b'{"b": 2}'
    assert not list(out.rglob("*.part"))
    again = sync(volume, out, files)
    assert (again.copied, again.present, again.missing) == (0, 4, 0)
    gone = sync(
        volume, tmp_path / "other", [PurePosixPath("landing/stats/x/nba/2023-24/d/none.json")]
    )
    assert gone.missing == 1


def test_a_file_replaced_since_the_copy_is_taken_again_and_nothing_else(tmp_path: Path) -> None:
    """A second landing the same day keeps its path: the copy takes the later one (#1238)."""
    volume = _volume(tmp_path / "volume")
    out = tmp_path / "mirror"
    files = plan(volume, ["nba"], ["2023-24", "2024-25"])
    sync(volume, out, files)
    late = PurePosixPath("landing/stats/playergamelogs/nba/2024-25/2025-04-14/regular.json")
    volume.write_bytes(late, b'{"b": 3}')
    copied_at = out.joinpath(*late.parts).stat().st_mtime
    os.utime(tmp_path.joinpath("volume", *late.parts), (copied_at + 60, copied_at + 60))
    again = sync(volume, out, files)
    assert (again.copied, again.present) == (1, 3)
    assert out.joinpath(*late.parts).read_bytes() == b'{"b": 3}'


def test_a_file_replaced_while_it_was_read_is_taken_on_the_next_sync(tmp_path: Path) -> None:
    late = PurePosixPath("landing/stats/playergamelogs/nba/2024-25/2025-04-14/regular.json")

    class Replaced(LocalBackend):
        listed = 100.0  # by the source's own clock

        def modified(self, path: PurePosixPath) -> float | None:
            return self.listed

    volume = Replaced(tmp_path / "volume")
    volume.write_bytes(late, b"old")
    out = tmp_path / "mirror"
    assert sync(volume, out, [late]).copied == 1
    # replaced a second after the listing, long before the copy was written here
    volume.write_bytes(late, b"new")
    volume.listed = 101.0
    assert sync(volume, out, [late]).copied == 1
    assert out.joinpath(*late.parts).read_bytes() == b"new"
    assert sync(volume, out, [late]).present == 1


class Flaky:
    """A source whose first two reads of each file fail, as a rate-limited Files API does."""

    def __init__(self, inner: LocalBackend) -> None:
        self.inner = inner
        self.fails: dict[str, int] = {}

    def list_directory(self, directory: PurePosixPath) -> list[tuple[PurePosixPath, bool]]:
        return self.inner.list_directory(directory)

    def modified(self, path: PurePosixPath) -> float | None:
        return self.inner.modified(path)

    def list_files(self, directory: PurePosixPath) -> list[PurePosixPath]:
        return self.inner.list_files(directory)

    def read_bytes(self, path: PurePosixPath) -> bytes | None:
        n = self.fails.get(str(path), 0)
        if n < 2:
            self.fails[str(path)] = n + 1
            raise RuntimeError("HTTP 429 RESOURCE_EXHAUSTED")
        return self.inner.read_bytes(path)


def test_a_rate_limited_read_is_retried_in_later_rounds(tmp_path: Path) -> None:
    volume = Flaky(_volume(tmp_path / "volume"))
    files = plan(volume, ["nba"], ["2023-24"])
    pauses: list[float] = []
    done = sync(volume, tmp_path / "mirror", files, workers=2, sleep=pauses.append)
    assert (done.copied, done.missing, done.failed) == (3, 0, [])
    assert pauses == [30.0, 60.0], "two rounds of retries, the pause doubling"
    stuck = sync(
        Flaky(_volume(tmp_path / "v2")), tmp_path / "m2", files, rounds=2, sleep=pauses.append
    )
    assert stuck.copied == 0 and len(stuck.failed) == 3


def test_the_fallback_mirror_takes_every_season_and_the_run_logs_without_sidecars(
    tmp_path: Path,
) -> None:
    """The fallback build mirrors the whole landing (#989): every season, the ops logs."""
    files = plan(_volume(tmp_path / "volume"), ["nba", "wnba"], ["all"], ops=True, sidecars=False)
    assert [f.as_posix() for f in files] == [
        "landing/_ops/ingest_log/2024-04-15/run.json",
        "landing/espn/injuries/nba/2023-24/2024-03-01/league.json",
        "landing/stats/playergamelogs/nba/2023-24/2024-04-15/regular.json",
        "landing/stats/playergamelogs/nba/2024-25/2025-04-14/regular.json",
        "landing/stats/playergamelogs/wnba/2024/2024-09-20/regular.json",
    ]
