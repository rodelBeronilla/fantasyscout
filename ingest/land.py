"""``fs-ingest land``: run one source for one league-season and record the run.

The run itself never raises on a failed request (SPEC.md: a failed source never fails
the run; it is logged). The process exit code does reflect failures, so a scheduled
workflow can raise an incident while everything that did land stays landed.
"""

from __future__ import annotations

import json
import os
import signal
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Literal

from ingest.bref import THROTTLE as BREF_THROTTLE
from ingest.bref import BrefSalariesIngestor
from ingest.careers import land_careers
from ingest.espn import EspnIngestor, EspnPlanner
from ingest.espn_fantasy import EspnFantasyIngestor, draft_order_due
from ingest.espn_news import EspnNewsIngestor
from ingest.http import Throttle, ThrottledClient
from ingest.injury_report import InjuryReportIngestor, ReportHistoryIngestor
from ingest.landing import League, eastern_date, eastern_today
from ingest.lineups import LineupsIngestor
from ingest.props import EspnPropsIngestor, OddsApiIngestor
from ingest.referee_assignments import RefereeAssignmentsIngestor
from ingest.rss import land_feeds
from ingest.run import Only, RunSummary, describe, only_from_run_log
from ingest.sleeper import SleeperIngestor
from ingest.stats import SeasonType, ShotsScope, StatsIngestor, StatsPlanner, season_label
from ingest.store import Backend, Landing, LocalBackend, VolumeBackend, credentials_from_env
from ingest.transactions import TransactionsIngestor
from ingest.youtube import land_channels

Source = Literal["stats", "espn", "reports", "bref", "movement", "rss", "youtube"]
BackendKind = Literal["local", "volume"]
Pace = Literal["spec", "adaptive"]

RUN_LOG_DIR = PurePosixPath("landing/_ops/ingest_log")

# Every endpoint a bronze model reads. Databricks read_files fails on a path that does not
# exist yet, so these directories are created before any build and on every ingest run.
ENDPOINT_DIRS: dict[str, tuple[str, ...]] = {
    "stats": (
        "scheduleleaguev2",
        "commonallplayers",
        "leaguegamelog",
        "playergamelogs",
        "boxscoretraditionalv3",
        "boxscoreadvancedv3",
        "playbyplayv3",
        "shotchartdetail",
        "commonteamroster",
        "leaguestandingsv3",
        "leaguedashptstats",
        "leaguehustlestatsplayer",
        "gamerotation",
        "boxscoresummaryv3",
        "boxscorematchupsv3",
        "teamgamelogs",
        "leaguedashplayerbiostats",
        "drafthistory",
        "draftcombinestats",
        "synergyplaytypes",
        "leaguedashplayerptshot",
        "leaguedashptdefend",
    ),
    "espn": (
        "scoreboard",
        "summary",
        "teams",
        "roster",
        "depthcharts",
        "injuries",
        "transactions",
        "fantasy_players",
        "fantasy_adp",
        "news",
        "prop_bets",
    ),
    "league": ("injury_report", "daily_lineups", "player_movement", "referee_assignments"),
    "sleeper": ("players", "trending"),
    "odds_api": ("player_props",),
    "bref": ("salaries",),
    "manual": ("saved_tables",),
    "rss": ("items",),
    # channels' videos and, from the home runner, their transcripts (ingest/youtube.py)
    "youtube": ("videos", "transcripts"),
    # the local model's claims from the news (ai/claims.py)
    "ai": ("claims",),
}


def landing_dirs() -> list[PurePosixPath]:
    dirs = [RUN_LOG_DIR]
    for source, endpoints in ENDPOINT_DIRS.items():
        dirs.extend(PurePosixPath("landing", source, endpoint) for endpoint in endpoints)
    return dirs


def ensure_landing_dirs(backend: Backend) -> int:
    """Create every known landing directory; returns how many were ensured."""
    dirs = landing_dirs()
    for path in dirs:
        backend.ensure_directory(path)
    return len(dirs)


@dataclass(frozen=True)
class LandOptions:
    source: Source
    league: League
    season: str | None = None
    season_type: SeasonType = "Regular Season"
    shots: ShotsScope = "game"
    pace: Pace = "spec"
    since: date | None = None
    until: date | None = None
    full_refresh: bool = False
    dry_run: bool = False
    backend: BackendKind = "local"
    root: Path = Path(".")
    window_days: int = 7
    # Days of upcoming ESPN scoreboards a daily run lands after the window, for betting lines.
    ahead_days: int = 7
    # reports only: land one official injury report per day over the window (the 5 pm one)
    # instead of the day's feeds.
    history: bool = False
    # A replay: only these endpoints or endpoint:key pairs (stats and espn), plus the keys an
    # earlier run's log (a landing path) says failed or were missing.
    only: tuple[str, ...] = ()
    from_run_log: str | None = None
    # A sweep: fetch the game payloads of the last N days again, settled or not, for the
    # corrections the leagues post after the two-day settle window.
    resettle_days: int | None = None


def default_season(league: League, today: date) -> str:
    """The season in progress or most recently finished.

    The WNBA plays May to October within one calendar year. The NBA season starts in
    October and is labelled by both years.
    """
    if league == "wnba":
        return season_label("wnba", today.year if today.month >= 5 else today.year - 1)
    return season_label("nba", today.year if today.month >= 10 else today.year - 1)


def make_backend(kind: BackendKind, root: Path, env: Mapping[str, str] = os.environ) -> Backend:
    if kind == "local":
        return LocalBackend(root)
    host, token = env.get("DATABRICKS_HOST", ""), env.get("DATABRICKS_TOKEN", "")
    auth = credentials_from_env(env)
    if not host or (auth is None and not token):
        msg = (
            "backend 'volume' needs DATABRICKS_HOST and either DATABRICKS_CLIENT_ID with "
            "DATABRICKS_CLIENT_SECRET (the ingest's service principal) or DATABRICKS_TOKEN"
        )
        raise SystemExit(msg)
    return VolumeBackend(host, token, auth=auth)


def plan_lines(opts: LandOptions, season: str, since: date, until: date) -> Sequence[str]:
    """What a run would do, for ``--dry-run``. No network."""
    lines = [
        f"{opts.source} {opts.league} {season} ({opts.season_type}), window {since} to {until}, "
        f"backend={opts.backend}, full_refresh={opts.full_refresh}, pace={opts.pace}"
    ]
    if opts.source == "stats" and opts.history:
        lines.append(
            "  every NBA player game log from 1996-97 to 2017-18, one request a season and type,"
            " and the draft combine from 2000-01 (#1210)"
        )
    elif opts.source == "stats":
        planner = StatsPlanner(opts.league, season, opts.season_type, opts.shots)
        lines.extend(f"  {r.endpoint} key={r.key}" for r in planner.season_requests())
        if opts.shots == "team-season":
            lines.append("  shotchartdetail once per team for the whole season")
        lines.append(
            "  then per game in window: "
            + ", ".join(r.endpoint for r in planner.game_requests("<game>"))
        )
        if day := planner.day_requests(since):
            lines.append(
                "  then per game date in window: "
                + ", ".join(f"{r.endpoint} {r.key.split('-', 1)[0]}" for r in day)
            )
        lines.append("  then commonteamroster for every team in the season or the player directory")
    elif opts.source == "movement":
        lines.append("  the NBA's whole player movement feed, every move since 2015, once (#794)")
    elif opts.source == "rss":
        lines.append("  each of the league's feeds in ingest/rss_feeds.toml, once, conditionally")
    elif opts.source == "youtube":
        lines.append(
            "  each of the league's channels in ingest/youtube_channels.toml: its video feed"
        )
        lines.append(
            "  then the captions of its new videos, one at a time, stopping at any bot check"
        )
    elif opts.source == "bref":
        lines.append(
            "  Basketball-Reference's payroll page for each of 30 teams, 4 s or more apart"
        )
    elif opts.source == "espn" and opts.history:
        lines.append("  ESPN fantasy's market for the season, once, under fantasy_adp (#786)")
    elif opts.source == "reports" and opts.history:
        days = (until - since).days + 1
        lines.append(f"  the 5 pm Eastern official injury report for each of {days} day(s), parsed")
    elif opts.source == "reports":
        lines.append(
            "  the league's newest official injury report, parsed, unless it already landed"
        )
        if opts.league == "nba":
            lines.append("  and today's starting lineups (Expected, then Confirmed before tip-off)")
            lines.append("  and the NBA's player movement feed (the last 180 days)")
            lines.append(
                "  and Sleeper's trending adds and drops, with its player directory once a day"
            )
        lines.append("  and today's referee assignments, parsed, once a day")
        lines.append("  and ESPN's latest 100 transactions")
        lines.append(
            "  and ESPN fantasy's market: draft position and how widely each player is rostered"
        )
        lines.append("  and ESPN's latest 50 headlines, with the players they are about")
        lines.append("  and the outlets' RSS feeds for the league (ingest/rss_feeds.toml)")
        lines.append("  and prop lines (private): DraftKings via ESPN, The Odds API with a key")
    else:
        days = (until - since).days + 1
        lines.append(f"  scoreboard for {days} day(s), then summary per completed event")
        lines.append("  then teams, roster per team, injuries")
        lines.append(
            f"  and, when the window ends today, {opts.ahead_days} days of upcoming scoreboards"
        )
        lines.append(
            "  and, once a regular-season game is on them up to tomorrow's, ESPN fantasy's draft"
            " order for the season, once, under fantasy_adp (#847)"
        )
    if opts.only or opts.from_run_log:
        only = ", ".join(Only.parse(opts.only).specs()) or "(from the run log)"
        lines.append(
            f"  only {only}" + (f" + failures in {opts.from_run_log}" if opts.from_run_log else "")
        )
    return lines


def _announce_pace(host: str, gap: float, reason: str) -> None:
    print(f"pace {host}: gap now {gap:.2f}s ({reason})")


def run_log_path(summary: RunSummary, run_id: str, day: date | None = None) -> PurePosixPath:
    """The run log sits under the ingest date, like the payloads, not the wall-clock date."""
    folder = (day or eastern_date(summary.started_at)).isoformat()
    name = f"{summary.source}-{summary.league}-{summary.season}-{run_id}.json"
    return RUN_LOG_DIR / folder / name


class StoppedError(BaseException):
    """The job was told to stop (SIGTERM); the run ends and the indexes are written.

    A BaseException, like KeyboardInterrupt, so the ingestors' "a failed request never fails
    the run" handlers do not swallow it when the signal lands mid-request.
    """


class StoppingOnSigterm:
    """Turn SIGTERM into an exception so ``finally`` blocks run (a cancelled Actions job)."""

    def __enter__(self) -> None:
        self._previous: object = None
        if hasattr(signal, "SIGTERM"):
            try:
                self._previous = signal.signal(signal.SIGTERM, self._raise)
            except ValueError:  # not the main thread
                self._previous = None

    def __exit__(self, *exc: object) -> None:
        if self._previous is not None:
            signal.signal(signal.SIGTERM, self._previous)  # type: ignore[arg-type]

    @staticmethod
    def _raise(signum: int, frame: object) -> None:
        raise StoppedError(f"signal {signum}")


def replay_filter(opts: LandOptions, backend: Backend) -> Only | None:
    """The keys a replay is limited to: --only, plus what an earlier run's log says failed."""
    only = Only.parse(opts.only)
    if opts.from_run_log:
        body = backend.read_bytes(PurePosixPath(opts.from_run_log))
        if body is None:
            raise SystemExit(f"run log not found: {opts.from_run_log}")
        only = only.merged(only_from_run_log(body))
        if not only:
            print(f"nothing to replay: {opts.from_run_log} names no failed or missing request")
    return only or None


def _run_source(
    opts: LandOptions,
    client: ThrottledClient,
    landing: Landing,
    season: str,
    since: date,
    until: date,
    today: date,
    env: Mapping[str, str],
    only: Only | None = None,
) -> RunSummary:
    """Run the ingestors of one source over the window and return the summary."""
    if opts.source == "stats" and opts.history:
        if opts.league != "nba":
            raise SystemExit("career history is NBA only")
        summary = land_careers(client, landing, season)
    elif opts.source == "stats":
        summary = StatsIngestor(
            client,
            landing,
            StatsPlanner(opts.league, season, opts.season_type, opts.shots),
            only=only,
        ).run(since=since, until=until)
    elif opts.source == "movement":
        summary = RunSummary("league", opts.league, season, datetime.now(UTC))
        TransactionsIngestor(client, landing, opts.league, season).land_movement_history(summary)
        for failure in landing.flush():
            summary.fail(failure.endpoint, failure.key, failure.error)
        summary.pacing = client.pacing()
    elif opts.source == "rss":
        summary = RunSummary("rss", opts.league, season, datetime.now(UTC))
        land_feeds(landing, opts.league, season, summary)
        for failure in landing.flush():
            summary.fail(failure.endpoint, failure.key, failure.error)
    elif opts.source == "youtube":
        summary = RunSummary("youtube", opts.league, season, datetime.now(UTC))
        land_channels(landing, opts.league, season, summary, env)
        for failure in landing.flush():
            summary.fail(failure.endpoint, failure.key, failure.error)
    elif opts.source == "bref":
        summary = BrefSalariesIngestor(client, landing, opts.league, season).run()
    elif opts.source == "espn" and opts.history:
        summary = RunSummary("espn", opts.league, season, datetime.now(UTC))
        EspnFantasyIngestor(client, landing, opts.league, season, history=True).land_into(summary)
        for failure in landing.flush():
            summary.fail(failure.endpoint, failure.key, failure.error)
        summary.pacing = client.pacing()
    elif opts.source == "reports" and opts.history:
        summary = ReportHistoryIngestor(
            client, landing, opts.league, season, since=since, until=until
        ).run()
    elif opts.source == "reports":
        summary = InjuryReportIngestor(client, landing, opts.league, season).run()
        LineupsIngestor(client, landing, opts.league, season).land_into(summary)
        RefereeAssignmentsIngestor(client, landing, opts.league, season).land_into(summary)
        TransactionsIngestor(client, landing, opts.league, season).land_into(summary)
        EspnFantasyIngestor(client, landing, opts.league, season).land_into(summary)
        EspnNewsIngestor(client, landing, opts.league, season).land_into(summary)
        land_feeds(landing, opts.league, season, summary)
        SleeperIngestor(client, landing, opts.league, season).land_into(summary)
        EspnPropsIngestor(client, landing, opts.league, season).land_into(summary)
        odds_key = env.get("ODDS_API_KEY", "")
        OddsApiIngestor(client, landing, opts.league, season, odds_key).land_into(summary)
        for failure in landing.flush():
            summary.fail(failure.endpoint, failure.key, failure.error)
        summary.pacing = {**client.pacing(), **summary.pacing}  # the feeds' own client's too
    else:
        # Only a run that ends today looks ahead; a backfill's window is in the past.
        ahead = opts.ahead_days if until == today else 0
        espn = EspnIngestor(client, landing, EspnPlanner(opts.league, season), only=only)
        summary = espn.run(since=since, until=until, ahead=ahead)
        # The season's draft order, once, from the eve of its first game (#847): the market
        # prior's input. Not from a backfill's window in the past, nor from a replay.
        if until == today and only is None and draft_order_due(espn.regular_season_days, today):
            EspnFantasyIngestor(client, landing, opts.league, season, keep=True).land_into(summary)
            for failure in landing.flush():
                summary.fail(failure.endpoint, failure.key, failure.error)
            summary.pacing = client.pacing()
    return summary


def land(
    opts: LandOptions, *, today: date | None = None, env: Mapping[str, str] = os.environ
) -> RunSummary | None:
    """Run the ingest. Returns the summary, or None for a dry run.

    ``today`` is the leagues' date (Eastern), the date the payloads land under and the end of
    the default window; the ingestors key by the same date.
    """
    today = today or eastern_today()
    season = opts.season or default_season(opts.league, today)
    until = opts.until or today
    since = opts.since or until - timedelta(days=opts.window_days - 1)

    if opts.dry_run:
        for line in plan_lines(opts, season, since, until):
            print(line)
        return None

    backend = make_backend(opts.backend, opts.root, env)
    if isinstance(backend, VolumeBackend):
        # Fail here, loudly, rather than once per request inside the run.
        created = backend.ensure_volume()
        print("volume: " + ", ".join(f"{k} {v}" for k, v in created.items()))
    ensure_landing_dirs(backend)
    run_id = uuid.uuid4().hex[:12]
    landing = Landing(
        backend,
        ingest_date=today,
        full_refresh=opts.full_refresh,
        workers=4 if isinstance(backend, VolumeBackend) else 1,
        resettle_since=today - timedelta(days=opts.resettle_days) if opts.resettle_days else None,
        run_id=run_id,
    )
    if opts.resettle_days:
        print(f"resettle: games since {landing.resettle_since} are fetched again")
    only = replay_filter(opts, backend)
    if only:
        print("replay: only " + ", ".join(only.specs()))
    throttle = Throttle.adaptive() if opts.pace == "adaptive" else Throttle.spec()
    if opts.source == "bref":
        throttle = BREF_THROTTLE  # its own, slower pace (ingest/bref.py)
    try:
        with (
            StoppingOnSigterm(),
            ThrottledClient(throttle, on_pace_change=_announce_pace) as client,
        ):
            # Every sidecar records what the request that produced its payload cost.
            landing.request_stats = lambda: client.last_request
            summary = _run_source(opts, client, landing, season, since, until, today, env, only)
    finally:
        # Whatever ended the run (a cancelled job sends SIGTERM), the indexes record what landed.
        landing.flush()
        landing.close()
    record = {
        **summary.to_dict(),
        "run_id": run_id,
        "window": {"since": since.isoformat(), "until": until.isoformat()},
        "full_refresh": opts.full_refresh,
        "backend": opts.backend,
        "finished_at": datetime.now(UTC).isoformat(),
    }
    try:
        backend.write_bytes(
            run_log_path(summary, run_id, today), (json.dumps(record, indent=2) + "\n").encode()
        )
        logged = f"run {run_id} logged to {run_log_path(summary, run_id, today)}"
    except Exception as exc:  # the summary must still reach the operator
        summary.fail("_ops", "ingest_log", exc)
        logged = f"run {run_id}: could not write the run log ({type(exc).__name__}: {exc})"
    for line in describe(summary):
        print(line)
    print(logged)
    return summary
