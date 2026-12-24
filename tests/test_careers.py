from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx

from ingest.careers import career_requests, land_careers
from ingest.http import Throttle, ThrottledClient
from ingest.land import LandOptions, plan_lines
from ingest.store import Landing, LocalBackend

TODAY = date(2026, 12, 23)


def test_logs_stop_where_box_scores_start_and_no_game_list_is_asked_for() -> None:
    planned = career_requests(TODAY)
    logs = [(p.season, r.key) for p, r in planned if r.endpoint == "playergamelogs"]
    assert logs[0] == ("1996-97", "base-regular-season")
    assert logs[-1] == ("2017-18", "base-playoffs")
    assert len(logs) == 44
    combine = [p.season for p, r in planned if r.endpoint == "draftcombinestats"]
    assert (combine[0], combine[-1]) == ("2000-01", "2026-27")
    assert {r.endpoint for _, r in planned} == {"playergamelogs", "draftcombinestats"}


def test_each_payload_lands_under_its_own_season_once(tmp_path: Path) -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, json={"resultSets": [{"headers": ["A"], "rowSet": [[1]]}]})

    def run() -> bool:
        client = ThrottledClient(
            Throttle(max_retries=0),
            transport=httpx.MockTransport(handler),
            sleep=lambda _: None,
            clock=lambda: 0.0,
        )
        landing = Landing(LocalBackend(tmp_path), ingest_date=TODAY)
        return land_careers(client, landing, "2026-27").ok

    assert run()
    base = tmp_path / "landing/stats"
    assert (base / "playergamelogs/nba/1996-97/2026-12-23/base-playoffs.json").exists()
    assert (base / "draftcombinestats/nba/2000-01/2026-12-23/season.json").exists()
    first = len(asked)
    assert first == len(career_requests(TODAY))
    assert run()
    assert len(asked) == first  # a second run the same day asks for nothing


def test_the_dry_run_names_the_plan() -> None:
    lines = plan_lines(
        LandOptions(source="stats", league="nba", history=True), "2026-27", TODAY, TODAY
    )
    assert any("1996-97" in line for line in lines)
    assert not any("leaguegamelog" in line for line in lines)
