from __future__ import annotations

import json
import random
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from ingest.http import League, Throttle, ThrottledClient
from ingest.land import LandOptions, plan_lines
from ingest.run import RunSummary, describe
from ingest.stats import (
    CLOSURE_STATS,
    TRACKING_MEASURES,
    StatsIngestor,
    StatsPlanner,
    box_behind_the_log,
    box_player_totals,
    gamelog_team_totals,
    games_in_window,
    parse_result_set,
    season_label,
    teams_in_payload,
)
from ingest.store import Landing, LocalBackend

FIXTURES = Path(__file__).parent / "fixtures" / "stats"


# Season-level payloads every run lands: schedule, player directory, team game log, the three
# player game logs (Advanced, Usage, Misc) and standings.
SEASON_REQUESTS = 7


def fixture(endpoint: str) -> bytes:
    return (FIXTURES / f"{endpoint}.json").read_bytes()


def fixture_for(request: httpx.Request) -> bytes:
    """The recorded payload for a request: by endpoint, then by measure set where one applies."""
    endpoint = request.url.path.rsplit("/", 1)[-1]
    tracking = request.url.params.get("PtMeasureType")
    measure = request.url.params.get("MeasureType", "Advanced")
    if tracking:
        return fixture(f"{endpoint}_{tracking.lower()}")
    if endpoint == "playergamelogs" and measure != "Advanced":
        return fixture(f"{endpoint}_{measure.lower()}")
    return fixture(endpoint)


def fixture_client(status_for: dict[str, int] | None = None) -> ThrottledClient:
    """A client that answers every stats endpoint from the recorded fixtures."""
    status_for = status_for or {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-nba-stats-origin"] == "stats"
        endpoint = request.url.path.rsplit("/", 1)[-1]
        status = status_for.get(endpoint, 200)
        if status != 200:
            return httpx.Response(status, text="nope")
        return httpx.Response(200, content=fixture_for(request))

    return ThrottledClient(
        Throttle(max_retries=1),
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
        clock=lambda: 0.0,
        rng=random.Random(0),
    )


def every_team() -> set[str]:
    """The teams a run fetches rosters for: the season's game log and the player directory."""
    return teams_in_payload(fixture("leaguegamelog")) | teams_in_payload(
        fixture("commonallplayers")
    )


def test_teams_in_payload_skips_players_without_a_team() -> None:
    teams = teams_in_payload(fixture("commonallplayers"))
    assert teams and "0" not in teams
    assert teams_in_payload(None) == set()


def test_rosters_land_for_every_team_with_no_games_in_the_window(tmp_path: Path) -> None:
    """Out of season there are no games, yet the board drafts from these rosters."""
    now = datetime(2026, 12, 1, 12, tzinfo=UTC)
    summary = StatsIngestor(
        fixture_client(),
        Landing(LocalBackend(tmp_path), ingest_date=now.date()),
        StatsPlanner("wnba", "2026"),
        now=now,
    ).run(since=date(2026, 11, 24), until=date(2026, 12, 1))
    assert summary.ok, summary.failures
    assert summary.games == 0
    rosters = {
        p.stem for p in (tmp_path / "landing/stats/commonteamroster/wnba/2026").rglob("*.json")
    }
    assert every_team() <= rosters


def test_season_labels() -> None:
    assert season_label("wnba", 2026) == "2026"
    assert season_label("nba", 2025) == "2025-26"
    assert season_label("nba", 2029) == "2029-30"


def test_planner_requests_have_stable_keys_and_required_params() -> None:
    planner = StatsPlanner("wnba", "2026")
    season = {(r.endpoint, r.key): r for r in planner.season_requests()}
    assert len(season) == len(planner.season_requests()) == SEASON_REQUESTS
    assert {endpoint for endpoint, _ in season} == {
        "scheduleleaguev2",
        "commonallplayers",
        "leaguegamelog",
        "playergamelogs",
        "leaguestandingsv3",
    }
    assert season["leaguestandingsv3", "regular-season"].params["SeasonType"] == "Regular Season"
    logs = {k: r.params["MeasureType"] for (e, k), r in season.items() if e == "playergamelogs"}
    assert logs == {
        "advanced-regular-season": "Advanced",
        "usage-regular-season": "Usage",
        "misc-regular-season": "Misc",
    }
    assert season["leaguegamelog", "team-regular-season"].params["LeagueID"] == "10"
    assert (
        season["scheduleleaguev2", "season"].url("wnba")
        == "https://stats.wnba.com/stats/scheduleleaguev2"
    )

    game = {r.endpoint: r for r in planner.game_requests("1022600330")}
    assert set(game) == {
        "boxscoretraditionalv3",
        "playbyplayv3",
        "shotchartdetail",
    }
    assert all(r.key == "1022600330" for r in game.values())
    shots = game["shotchartdetail"].params
    assert shots["ContextMeasure"] == "FGA" and shots["TeamID"] == "0" and shots["PlayerID"] == "0"
    assert shots["SeasonType"] == "Regular Season" and "RookieYear" in shots

    rosters = planner.roster_requests(["2", "1", "2"])
    assert [r.key for r in rosters] == ["1", "2"]
    assert rosters[0].url("nba") == "https://stats.nba.com/stats/commonteamroster"
    assert StatsPlanner("nba", "2025-26", "Playoffs").gamelog_request().key == "team-playoffs"


def test_the_nba_also_plans_what_explains_a_game() -> None:
    """Stints, inactives and matchups: one call per game each, NBA only, from 2017-18 (#1210)."""
    context = {"gamerotation", "boxscoresummaryv3", "boxscorematchupsv3"}
    game = {r.endpoint: r for r in StatsPlanner("nba", "2026-27").game_requests("0022600385")}
    assert context <= set(game)
    assert all(game[e].key == game[e].params["GameID"] == "0022600385" for e in context)
    assert all(game[e].params["LeagueID"] == "00" for e in context)
    # the correction check reads the first request's payload as the box score
    first = StatsPlanner("nba", "2026-27").game_requests("0022600385")[0]
    assert first.endpoint == "boxscoretraditionalv3"
    before = {r.endpoint for r in StatsPlanner("nba", "2016-17").game_requests("0021600385")}
    wnba = {r.endpoint for r in StatsPlanner("wnba", "2026").game_requests("1022600330")}
    assert not context & (before | wnba)


def test_the_nba_season_also_plans_scoring_teams_bio_draft_and_play_types() -> None:
    planner = StatsPlanner("nba", "2026-27")
    extra = planner.nba_season_requests()
    keys = {(r.endpoint, r.key) for r in extra}
    assert len(keys) == len(extra) == 1 + 5 + 1 + 1 + 11 + 7
    assert ("synergyplaytypes", "cut-defensive-regular-season") not in keys
    assert {
        ("playergamelogs", "scoring-regular-season"),
        ("teamgamelogs", "four-factors-regular-season"),
        ("leaguedashplayerbiostats", "regular-season"),
        ("drafthistory", "all"),
        ("synergyplaytypes", "prballhandler-offensive-regular-season"),
        ("synergyplaytypes", "isolation-defensive-regular-season"),
    } <= keys
    everything = [(r.endpoint, r.key) for r in planner.season_requests()]
    assert keys <= set(everything) and len(everything) == len(set(everything))
    assert StatsPlanner("wnba", "2026").nba_season_requests() == []
    early = StatsPlanner("nba", "2014-15").nba_season_requests()
    assert "synergyplaytypes" not in {r.endpoint for r in early}


def test_parse_result_set_zips_headers_and_rows() -> None:
    rows = parse_result_set(fixture("leaguegamelog"))
    assert rows and {"GAME_ID", "GAME_DATE", "TEAM_ID", "PTS"} <= set(rows[0])
    assert parse_result_set(fixture("leaguegamelog"), "does-not-exist") == []
    assert parse_result_set(b'{"resultSets": []}') == []


def test_games_in_window_filters_and_groups_both_team_rows() -> None:
    games = games_in_window(fixture("leaguegamelog"))
    assert games, "fixture must contain at least one game"
    assert all(g.game_id.startswith("1022") for g in games)
    assert all(1 <= len(g.team_ids) <= 2 for g in games)
    assert games == sorted(games, key=lambda g: (g.game_date, g.game_id))
    first, last = games[0].game_date, games[-1].game_date
    assert games_in_window(fixture("leaguegamelog"), since=last) == [
        g for g in games if g.game_date >= last
    ]
    assert games_in_window(fixture("leaguegamelog"), until=first) == [
        g for g in games if g.game_date <= first
    ]
    assert games_in_window(fixture("leaguegamelog"), since=date(2099, 1, 1)) == []


def test_run_lands_everything_then_reruns_as_a_no_op(tmp_path: Path) -> None:
    planner = StatsPlanner("wnba", "2026")
    games = games_in_window(fixture("leaguegamelog"))
    teams = every_team()
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)

    first = StatsIngestor(
        fixture_client(), Landing(LocalBackend(tmp_path), ingest_date=now.date()), planner, now=now
    ).run()
    expected = SEASON_REQUESTS + 3 * len(games) + len(teams)
    assert first.ok, first.failures
    assert first.games == len(games)
    assert first.landed == expected and first.unchanged == 0 and first.skipped == 0
    assert (
        tmp_path / "landing/stats/leaguegamelog/wnba/2026/2026-10-27/team-regular-season.json"
    ).exists()
    assert (tmp_path / "landing/stats/shotchartdetail/wnba/2026/_index.json").exists()
    sidecar = json.loads(
        (
            tmp_path
            / "landing/stats/leaguegamelog/wnba/2026/2026-10-27/team-regular-season.meta.json"
        ).read_text()
    )
    assert sidecar["params"]["LeagueID"] == "10" and sidecar["status"] == 200

    asked: list[str] = []

    def counting(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path.rsplit("/", 1)[-1])
        known = asked[-1] == "leaguegamelog"
        return httpx.Response(200 if known else 500, content=fixture(asked[-1]) if known else b"")

    silent = ThrottledClient(
        Throttle(max_retries=0),
        transport=httpx.MockTransport(counting),
        sleep=lambda _: None,
        clock=lambda: 0.0,
    )
    again = StatsIngestor(
        silent, Landing(LocalBackend(tmp_path), ingest_date=now.date()), planner, now=now
    ).run()
    assert asked == ["leaguegamelog"], "a same-day rerun asks for the list of games alone"
    assert again.ok and again.skipped == expected - 1 and again.landed == 0


def test_a_late_run_lands_the_games_played_since_the_morning(tmp_path: Path) -> None:
    """The night's games are found the same day, and are all that is fetched for them."""
    planner = StatsPlanner("wnba", "2026")
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    whole = json.loads(fixture("leaguegamelog"))
    rows = whole["resultSets"][0]["rowSet"]
    at = whole["resultSets"][0]["headers"].index("GAME_ID")
    late = rows[0][at]
    morning = json.loads(fixture("leaguegamelog"))
    morning["resultSets"][0]["rowSet"] = [r for r in rows if r[at] != late]
    log = json.dumps(morning).encode()
    asked: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.path.endswith("/leaguegamelog"):
            return httpx.Response(200, content=log)
        return httpx.Response(200, content=fixture_for(request))

    def run() -> RunSummary:
        client = ThrottledClient(
            Throttle(max_retries=0),
            transport=httpx.MockTransport(serve),
            sleep=lambda _: None,
            clock=lambda: 0.0,
        )
        landing = Landing(LocalBackend(tmp_path), ingest_date=now.date())
        return StatsIngestor(client, landing, planner, now=now).run()

    assert run().ok
    asked.clear()
    log = json.dumps(whole).encode()
    assert run().ok
    assert sum("leaguegamelog" in url for url in asked) == 1
    # beside that game's own payloads, the rosters of two teams the morning's list did not name
    games = [url for url in asked if "GameID=" in url]
    assert len(games) == 3 and all(f"GameID={late}" in url for url in games)
    assert len(asked) == 1 + len(games) + 2


def test_a_late_run_refused_the_game_list_plans_from_the_mornings(tmp_path: Path) -> None:
    """A box score the morning missed is still fetched when the list cannot be asked for again."""
    planner = StatsPlanner("wnba", "2026")
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)

    def run(status_for: dict[str, int]) -> RunSummary:
        landing = Landing(LocalBackend(tmp_path), ingest_date=now.date())
        return StatsIngestor(fixture_client(status_for), landing, planner, now=now).run()

    morning = run({"boxscoretraditionalv3": 500})
    late = run({"leaguegamelog": 500})
    assert late.games == morning.games > 0
    assert late.landed == morning.games, "the box scores the morning missed"
    assert not late.ok, "the refused list is still a failure of the run"


def test_failed_endpoint_is_recorded_and_the_rest_still_lands(tmp_path: Path) -> None:
    planner = StatsPlanner("wnba", "2026")
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    summary = StatsIngestor(
        fixture_client({"playbyplayv3": 500}),
        Landing(LocalBackend(tmp_path), ingest_date=now.date()),
        planner,
        now=now,
    ).run()
    games = games_in_window(fixture("leaguegamelog"))
    assert not summary.ok
    assert len(summary.failures) == len(games)
    assert {f.endpoint for f in summary.failures} == {"playbyplayv3"}
    assert "HTTP 500" in summary.failures[0].reason
    assert summary.landed == SEASON_REQUESTS + 2 * len(games) + len(every_team())
    text = "\n".join(describe(summary))
    assert "failed playbyplayv3/" in text and f"{len(games)} games in window" in text


def test_gamelog_failure_stops_game_planning_but_rosters_still_land(tmp_path: Path) -> None:
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    summary = StatsIngestor(
        fixture_client({"leaguegamelog": 403}),
        Landing(LocalBackend(tmp_path), ingest_date=now.date()),
        StatsPlanner("wnba", "2026"),
        now=now,
    ).run()
    # The other season requests, then a roster per team in the player directory.
    directory = teams_in_payload(fixture("commonallplayers"))
    assert summary.games == 0 and summary.landed == SEASON_REQUESTS - 1 + len(directory)
    assert [f.endpoint for f in summary.failures] == ["leaguegamelog"]
    rosters = {
        p.stem for p in (tmp_path / "landing/stats/commonteamroster/wnba/2026").rglob("*.json")
    }
    assert directory <= rosters


def test_team_season_scope_fetches_shots_once_per_team(tmp_path: Path) -> None:
    planner = StatsPlanner("wnba", "2026", shots_scope="team-season")
    assert [r.endpoint for r in planner.game_requests("x")] == [
        "boxscoretraditionalv3",
        "playbyplayv3",
    ]
    shots = planner.shot_requests(["2", "1"])
    assert [r.key for r in shots] == ["1-regular-season", "2-regular-season"]
    assert shots[0].params["GameID"] == "" and shots[0].params["TeamID"] == "1"
    assert StatsPlanner("wnba", "2026").shot_requests(["1"]) == []

    games = games_in_window(fixture("leaguegamelog"))
    teams = {t for g in games for t in g.team_ids}
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    summary = StatsIngestor(
        fixture_client(), Landing(LocalBackend(tmp_path), ingest_date=now.date()), planner, now=now
    ).run()
    assert summary.ok, summary.failures
    assert summary.landed == SEASON_REQUESTS + 2 * len(games) + len(teams) + len(every_team())
    assert (tmp_path / "landing/stats/shotchartdetail/wnba/2026/2026-10-27").exists()
    assert not any(
        p.name.startswith("1022")
        for p in (tmp_path / "landing/stats/shotchartdetail/wnba/2026/2026-10-27").iterdir()
    ), "no per-game shot payloads in team-season scope"


def test_open_circuit_stops_the_run_and_keeps_what_landed(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint == "playbyplayv3":
            raise httpx.ReadTimeout("silence")
        return httpx.Response(200, content=fixture_for(request))

    client = ThrottledClient(
        Throttle(breaker_timeouts=2, max_retries=5),
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
        clock=lambda: 0.0,
        rng=random.Random(0),
    )
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    summary = StatsIngestor(
        client,
        Landing(LocalBackend(tmp_path), ingest_date=now.date()),
        StatsPlanner("wnba", "2026"),
        now=now,
    ).run()
    assert not summary.ok
    assert summary.aborted is not None and "likely blocked" in summary.aborted
    assert summary.landed >= SEASON_REQUESTS + 1, (
        "season payloads and the first box score landed before the stop"
    )
    assert calls <= SEASON_REQUESTS + 1 + 2, "no further requests after the circuit opened"
    assert summary.pacing["stats.wnba.com"]["slowdowns"] >= 1
    text = "\n".join(describe(summary))
    assert "ABORTED" in text and "pacing stats.wnba.com" in text


def test_progress_heartbeat_is_printed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    planner = StatsPlanner("wnba", "2026")
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    ingestor = StatsIngestor(
        fixture_client(), Landing(LocalBackend(tmp_path), ingest_date=now.date()), planner, now=now
    )
    summary = ingestor.run()
    out = capsys.readouterr().out
    if summary.processed >= 25:
        assert "progress stats wnba 2026: 25 requests" in out
    else:
        assert "progress" not in out


BOX_GAME = "1022600330"  # the game the recorded box score is of
PER_GAME = ("boxscoretraditionalv3", "playbyplayv3", "shotchartdetail")


def gamelog_matching_the_box(box: bytes | None = None) -> bytes:
    """The recorded game log, agreeing with the recorded box score (or with ``box``) on its game.

    The recorded box score is cut to a few players, so it does not add up to the recorded log.
    It is also served for every game; the other games' rows name other teams, so they have
    nothing to compare.
    """
    log = json.loads(fixture("leaguegamelog"))
    headers = log["resultSets"][0]["headers"]
    sums = box_player_totals(box if box is not None else fixture("boxscoretraditionalv3"))
    for row in log["resultSets"][0]["rowSet"]:
        if row[headers.index("GAME_ID")] != BOX_GAME:
            continue
        team = str(row[headers.index("TEAM_ID")])
        for (column, _), value in zip(CLOSURE_STATS, sums[team], strict=True):
            row[headers.index(column)] = value
    return json.dumps(log).encode()


def box_with_one_more(stat: str) -> bytes:
    """The recorded box score after a correction: one more of ``stat`` for a home player."""
    box = json.loads(fixture("boxscoretraditionalv3"))
    box["boxScoreTraditional"]["homeTeam"]["players"][0]["statistics"][stat] += 1
    return json.dumps(box).encode()


def counting_client(
    payloads: dict[str, bytes] | None = None, *, box_game: bytes | None = None
) -> tuple[ThrottledClient, dict[str, int]]:
    """The fixture client, counting requests per endpoint.

    ``payloads`` replaces an endpoint's recording; ``box_game`` is the box score served for the
    game the recording is of, while every other game keeps the recording.
    """
    calls: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        calls[endpoint] = calls.get(endpoint, 0) + 1
        if (
            box_game is not None
            and endpoint == "boxscoretraditionalv3"
            and request.url.params.get("GameID") == BOX_GAME
        ):
            return httpx.Response(200, content=box_game)
        return httpx.Response(200, content=(payloads or {}).get(endpoint) or fixture_for(request))

    client = ThrottledClient(
        Throttle(max_retries=0),
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
        clock=lambda: 0.0,
        rng=random.Random(0),
    )
    return client, calls


def test_a_finished_game_is_fetched_until_settled_then_left_alone(tmp_path: Path) -> None:
    """Fixture games are played 2026-09-24; stat corrections are in two days later."""
    planner = StatsPlanner("wnba", "2026")
    games = len(games_in_window(fixture("leaguegamelog")))
    per_game = ("boxscoretraditionalv3", "playbyplayv3", "shotchartdetail")

    def run_on(day: date, *, full_refresh: bool = False) -> dict[str, int]:
        client, calls = counting_client({"leaguegamelog": gamelog_matching_the_box()})
        now = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
        landing = Landing(LocalBackend(tmp_path), ingest_date=day, full_refresh=full_refresh)
        summary = StatsIngestor(client, landing, planner, now=now).run()
        assert summary.ok, summary.failures
        return calls

    for day in (date(2026, 9, 25), date(2026, 9, 26)):  # the morning after, and once settled
        calls = run_on(day)
        assert all(calls.get(e) == games for e in per_game), calls
    later = run_on(date(2026, 9, 27))
    assert not any(later.get(e) for e in per_game), "a settled game is not fetched again"
    assert later.get("leaguegamelog") == 1 and later.get("commonteamroster")
    refreshed = run_on(date(2026, 9, 28), full_refresh=True)
    assert all(refreshed.get(e) == games for e in per_game), refreshed


def test_box_and_game_log_totals_are_compared_on_every_counting_stat_but_turnovers() -> None:
    box = fixture("boxscoretraditionalv3")
    sums = box_player_totals(box)
    assert set(sums) == {"1611661317", "1611661319"}
    assert "TOV" not in {column for column, _ in CLOSURE_STATS}
    assert all(len(total) == len(CLOSURE_STATS) for total in sums.values())
    log = gamelog_team_totals(gamelog_matching_the_box())
    assert log[(BOX_GAME, "1611661317")] == sums["1611661317"]
    assert not box_behind_the_log(log, BOX_GAME, box)
    # The league credits one more steal: the log has it, the box landed before it does not.
    corrected = gamelog_team_totals(gamelog_matching_the_box(box_with_one_more("steals")))
    assert box_behind_the_log(corrected, BOX_GAME, box)
    # A turnover moved is not a difference (a team's total holds turnovers no player has), and
    # a game the log does not have, or a payload that is not a box score, cannot be compared.
    assert not box_behind_the_log(log, BOX_GAME, box_with_one_more("turnovers"))
    assert not box_behind_the_log(log, "1022600999", box)
    assert not box_behind_the_log(corrected, BOX_GAME, b"not json")
    assert not box_behind_the_log(corrected, BOX_GAME, b'{"boxScoreTraditional": null}')


def run_stats(
    tmp_path: Path,
    day: date,
    log: bytes,
    *,
    box_game: bytes | None = None,
    since: date | None = None,
) -> dict[str, int]:
    """One run on ``day`` with the season game log ``log``; requests counted per endpoint."""
    client, calls = counting_client({"leaguegamelog": log}, box_game=box_game)
    now = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    landing = Landing(LocalBackend(tmp_path), ingest_date=day)
    summary = StatsIngestor(client, landing, StatsPlanner("wnba", "2026"), now=now).run(
        since=since, until=day
    )
    assert summary.ok, summary.failures
    return calls


def test_a_settled_game_the_game_log_has_moved_past_is_fetched_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The league corrects a stat days after the game: the log has it, the settled box does not."""
    before = gamelog_matching_the_box()
    for day in (date(2026, 9, 25), date(2026, 9, 26)):
        run_stats(tmp_path, day, before)
    settled = run_stats(tmp_path, date(2026, 9, 27), before)
    assert not any(settled.get(e) for e in PER_GAME)
    capsys.readouterr()
    # The correction is posted. The game is out of the run's window by now, and still looked at.
    corrected_box = box_with_one_more("steals")
    after = gamelog_matching_the_box(corrected_box)
    calls = run_stats(
        tmp_path, date(2026, 10, 2), after, box_game=corrected_box, since=date(2026, 9, 26)
    )
    assert all(calls.get(e) == 1 for e in PER_GAME), calls
    said = capsys.readouterr().out
    assert "corrections stats wnba 2026: 1 game" in said and BOX_GAME in said
    # The box landed now has the correction, so the next run leaves the game alone.
    later = run_stats(
        tmp_path, date(2026, 10, 3), after, box_game=corrected_box, since=date(2026, 9, 27)
    )
    assert not any(later.get(e) for e in PER_GAME)


def test_a_correction_the_box_score_does_not_have_yet_is_asked_for_once_a_day(
    tmp_path: Path,
) -> None:
    before = gamelog_matching_the_box()
    for day in (date(2026, 9, 25), date(2026, 9, 26)):
        run_stats(tmp_path, day, before)
    # The log is corrected first; the box score still answers with the old numbers.
    after = gamelog_matching_the_box(box_with_one_more("blocks"))
    for _ in range(2):
        calls = run_stats(tmp_path, date(2026, 10, 2), after, since=date(2026, 9, 26))
    assert not any(calls.get(e) for e in PER_GAME), "asked once that day, not on every run"
    again = run_stats(tmp_path, date(2026, 10, 3), after, since=date(2026, 9, 27))
    assert all(again.get(e) == 1 for e in PER_GAME), again


def test_a_correction_is_looked_for_over_the_whole_season(tmp_path: Path) -> None:
    """The league corrected a game of 2026-10-23 six weeks later, and publishing stopped (#1187)."""
    for day in (date(2026, 9, 25), date(2026, 9, 26)):
        run_stats(tmp_path, day, gamelog_matching_the_box())
    corrected_box = box_with_one_more("blocks")
    after = gamelog_matching_the_box(corrected_box)
    late = run_stats(
        tmp_path, date(2026, 11, 10), after, box_game=corrected_box, since=date(2026, 11, 3)
    )
    assert all(late.get(e) == 1 for e in PER_GAME), late


def test_usage_and_misc_game_logs_are_one_call_per_season_in_both_leagues() -> None:
    cases: tuple[tuple[League, str], ...] = (("wnba", "2026"), ("nba", "2025-26"))
    for league, season in cases:
        planner = StatsPlanner(league, season, "Playoffs")
        logs = {
            r.key: r.params for r in planner.season_requests() if r.endpoint == "playergamelogs"
        }
        assert set(logs) == {"advanced-playoffs", "usage-playoffs", "misc-playoffs"} | (
            {"scoring-playoffs"} if league == "nba" else set()
        )
        assert logs["usage-playoffs"]["MeasureType"] == "Usage"
        assert logs["misc-playoffs"]["MeasureType"] == "Misc"
        assert all(
            p["SeasonType"] == "Playoffs" and p["PerMode"] == "Totals" for p in logs.values()
        )
        assert all(p["DateFrom"] == "" and p["Season"] == season for p in logs.values())
    rows = parse_result_set(fixture("playergamelogs_usage"))
    assert rows and {"GAME_ID", "PLAYER_ID", "PCT_FGA", "PCT_AST", "PCT_TOV"} <= set(rows[0])
    misc = parse_result_set(fixture("playergamelogs_misc"))
    assert misc and {"GAME_ID", "PLAYER_ID", "PFD", "BLKA", "PTS_PAINT"} <= set(misc[0])


def test_tracking_is_planned_per_game_date_for_the_nba_only() -> None:
    day = date(2026, 1, 15)
    assert StatsPlanner("wnba", "2026").day_requests(day) == []
    requests = StatsPlanner("nba", "2025-26").day_requests(day)
    assert [(r.endpoint, r.key) for r in requests] == [
        ("leaguedashptstats", "passing-2026-01-15"),
        ("leaguedashptstats", "rebounding-2026-01-15"),
        ("leaguedashptstats", "possessions-2026-01-15"),
        ("leaguedashptstats", "drives-2026-01-15"),
        ("leaguedashptstats", "speeddistance-2026-01-15"),
        ("leaguedashptstats", "catchshoot-2026-01-15"),
        ("leaguedashptstats", "pullupshot-2026-01-15"),
        ("leaguedashptstats", "defense-2026-01-15"),
        ("leaguedashptstats", "posttouch-2026-01-15"),
        ("leaguedashptstats", "elbowtouch-2026-01-15"),
        ("leaguedashptstats", "painttouch-2026-01-15"),
        ("leaguedashplayerptshot", "very-tight-2026-01-15"),
        ("leaguedashplayerptshot", "tight-2026-01-15"),
        ("leaguedashplayerptshot", "open-2026-01-15"),
        ("leaguedashplayerptshot", "wide-open-2026-01-15"),
        ("leaguedashptdefend", "overall-2026-01-15"),
        ("leaguedashptdefend", "three-2026-01-15"),
        ("leaguedashptdefend", "rim-2026-01-15"),
        ("leaguehustlestatsplayer", "hustle-2026-01-15"),
    ]
    assert [r.params["PtMeasureType"] for r in requests[:11]] == list(TRACKING_MEASURES)
    for r in requests:
        assert r.params["DateFrom"] == r.params["DateTo"] == "01/15/2026"
        assert r.params["PerMode"] == "Totals" and r.params["LeagueID"] == "00"
        assert r.params["Season"] == "2025-26" and r.params["SeasonType"] == "Regular Season"
    assert requests[0].url("nba") == "https://stats.nba.com/stats/leaguedashptstats"
    assert "PtMeasureType" not in requests[-1].params
    # Tracking starts with 2013-14 and hustle with 2015-16; earlier seasons plan neither.
    assert StatsPlanner("nba", "2012-13").day_requests(date(2013, 1, 15)) == []
    early = StatsPlanner("nba", "2014-15").day_requests(date(2015, 1, 15))
    tracking = {"leaguedashptstats", "leaguedashplayerptshot", "leaguedashptdefend"}
    assert {r.endpoint for r in early} == tracking and len(early) == 11 + 4 + 3
    playoffs = StatsPlanner("nba", "2025-26", "Playoffs").day_requests(date(2026, 5, 1))
    assert playoffs and all(r.params["SeasonType"] == "Playoffs" for r in playoffs)


def test_tracking_fixtures_parse_to_one_row_per_player() -> None:
    names = [f"leaguedashptstats_{m.lower()}" for m in TRACKING_MEASURES]
    for name in [*names, "leaguehustlestatsplayer"]:
        rows = parse_result_set(fixture(name))
        assert rows, name
        assert {"PLAYER_ID", "TEAM_ID", "MIN"} <= set(rows[0]), name
        assert len({r["PLAYER_ID"] for r in rows}) == len(rows), name
    passing = parse_result_set(fixture("leaguedashptstats_passing"))[0]
    assert {"POTENTIAL_AST", "SECONDARY_AST", "PASSES_MADE"} <= set(passing)
    hustle = parse_result_set(fixture("leaguehustlestatsplayer"))[0]
    assert {"DEFLECTIONS", "CONTESTED_SHOTS", "BOX_OUTS"} <= set(hustle)


def test_nba_run_lands_tracking_per_game_date_until_settled(tmp_path: Path) -> None:
    """Fixture games are all played on 2026-09-24: one game date, one set of tracking calls."""
    planner = StatsPlanner("nba", "2025-26")
    dates = {g.game_date for g in games_in_window(fixture("leaguegamelog"))}
    assert dates == {date(2026, 9, 24)}
    tracking = {
        "leaguedashptstats": 11,
        "leaguedashplayerptshot": 4,
        "leaguedashptdefend": 3,
        "leaguehustlestatsplayer": 1,
    }

    def run_on(day: date, *, until: date | None = None) -> dict[str, int]:
        client, calls = counting_client()
        now = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
        landing = Landing(LocalBackend(tmp_path), ingest_date=day)
        summary = StatsIngestor(client, landing, planner, now=now).run(until=until)
        assert summary.ok, summary.failures
        return {e: calls.get(e, 0) for e in tracking}

    assert run_on(date(2026, 9, 25)) == tracking
    landed = tmp_path / "landing/stats/leaguedashptstats/nba/2025-26/2026-09-25"
    assert {p.name for p in landed.glob("*-2026-09-24.json")} == {
        f"{m.lower()}-2026-09-24.json" for m in TRACKING_MEASURES
    }
    hustle = tmp_path / "landing/stats/leaguehustlestatsplayer/nba/2025-26/2026-09-25"
    assert (hustle / "hustle-2026-09-24.json").exists()
    # Dates follow the window, as games do: a window that ends before the game plans none.
    assert run_on(date(2026, 9, 26), until=date(2026, 9, 23)) == dict.fromkeys(tracking, 0)
    assert run_on(date(2026, 9, 26)) == tracking
    assert run_on(date(2026, 9, 27)) == dict.fromkeys(tracking, 0), "a settled date is left alone"


def test_wnba_run_makes_no_tracking_calls(tmp_path: Path) -> None:
    client, calls = counting_client()
    now = datetime(2026, 9, 25, 12, tzinfo=UTC)
    landing = Landing(LocalBackend(tmp_path), ingest_date=now.date())
    summary = StatsIngestor(client, landing, StatsPlanner("wnba", "2026"), now=now).run()
    assert summary.ok, summary.failures
    assert calls["playergamelogs"] == 3
    assert "leaguedashptstats" not in calls and "leaguehustlestatsplayer" not in calls


def test_dry_run_plan_names_the_tracking_calls_for_the_nba_only() -> None:
    window = (date(2026, 1, 15), date(2026, 1, 15))
    nba = plan_lines(LandOptions("stats", "nba"), "2025-26", *window)
    assert any("playergamelogs key=usage-regular-season" in line for line in nba)
    assert any("playergamelogs key=misc-regular-season" in line for line in nba)
    per_date = [line for line in nba if "per game date" in line]
    assert len(per_date) == 1
    assert "leaguedashptstats passing" in per_date[0]
    assert "leaguehustlestatsplayer hustle" in per_date[0]
    wnba = plan_lines(LandOptions("stats", "wnba"), "2026", *window)
    assert any("usage-regular-season" in line for line in wnba)
    assert not any("per game date" in line for line in wnba)
