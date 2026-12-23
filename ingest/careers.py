"""Player game logs from before the box scores start, and the draft combine (#1210), once.

A whole season of box-score lines is one ``playergamelogs`` request, back to 1996-97. Only those
logs and the combine land here, never an old season's game log or schedule: the tables expect a
box score for every game those list, and the box scores start in 2018-19.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from ingest.http import CircuitOpenError, ThrottledClient
from ingest.run import RunSummary
from ingest.stats import SOURCE, Request, SeasonType, StatsIngestor, StatsPlanner, season_label
from ingest.store import Landing

FIRST_LOGS = 1996
FIRST_BOX_SCORES = 2018  # from here the daily landing holds every box score
FIRST_COMBINE = 2000
SEASON_TYPES: tuple[SeasonType, ...] = ("Regular Season", "Playoffs")


def career_requests(today: date) -> list[tuple[StatsPlanner, Request]]:
    """Every request of a career-history run, each with the planner of its season."""
    logs = []
    for year in range(FIRST_LOGS, FIRST_BOX_SCORES):
        for season_type in SEASON_TYPES:
            planner = StatsPlanner("nba", season_label("nba", year), season_type)
            logs.append((planner, planner.player_gamelogs_request("Base")))
    combine = []
    last = today.year if today.month >= 10 else today.year - 1
    for year in range(FIRST_COMBINE, last + 1):
        season = season_label("nba", year)
        params = {"LeagueID": "00", "SeasonYear": season}
        combine.append(
            (StatsPlanner("nba", season), Request("draftcombinestats", "season", params))
        )
    return [*logs, *combine]


def land_careers(client: ThrottledClient, landing: Landing, season: str) -> RunSummary:
    """Land them all; what already landed today is skipped, so a stopped run can start again."""
    summary = RunSummary(SOURCE, "nba", season, datetime.now(UTC))
    try:
        for planner, request in career_requests(landing.ingest_date):
            StatsIngestor(client, landing, planner)._try(request, summary)
    except CircuitOpenError as exc:
        summary.aborted = str(exc)
    for failure in landing.flush():
        summary.fail(failure.endpoint, failure.key, failure.error)
    summary.pacing = client.pacing()
    return summary
