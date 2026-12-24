"""Build a tiny landing directory from the recorded fixtures so dbt can run without the cloud.

    uv run python dbt/sample/build_sample.py

Writes dbt/sample/landing/... in the exact layout the ingestors use (payload plus sidecar).
Re-run it whenever a fixture changes; the output is committed.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

from ingest.landing import Sidecar, landing_key

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT.parent.parent / "tests" / "fixtures"
INGEST_DATE = date(2026, 10, 27)
FETCHED_AT = datetime(2026, 10, 27, 9, 15, tzinfo=UTC)

# (source, endpoint, fixture name, league, season, key)
PAYLOADS = [
    ("stats", "leaguegamelog", "leaguegamelog", "wnba", "2026", "team-regular-season"),
    ("stats", "scheduleleaguev2", "scheduleleaguev2", "wnba", "2026", "season"),
    ("stats", "commonallplayers", "commonallplayers", "wnba", "2026", "season"),
    ("stats", "boxscoretraditionalv3", "boxscoretraditionalv3", "wnba", "2026", "1022600330"),
    ("stats", "boxscoreadvancedv3", "boxscoreadvancedv3", "wnba", "2026", "1022600330"),
    ("stats", "playbyplayv3", "playbyplayv3", "wnba", "2026", "1022600330"),
    ("stats", "shotchartdetail", "shotchartdetail", "wnba", "2026", "1022600330"),
    ("stats", "playergamelogs", "playergamelogs", "wnba", "2026", "advanced-regular-season"),
    ("stats", "playergamelogs", "playergamelogs_usage", "wnba", "2026", "usage-regular-season"),
    ("stats", "playergamelogs", "playergamelogs_misc", "wnba", "2026", "misc-regular-season"),
    *(
        ("stats", "leaguedashptstats", f"leaguedashptstats_{m}", "nba", "2025-26", f"{m}-2026-01-15")
        for m in ("passing", "rebounding", "possessions", "drives", "speeddistance")
    ),
    ("stats", "leaguehustlestatsplayer", "leaguehustlestatsplayer", "nba", "2025-26", "hustle-2026-01-15"),
    ("stats", "gamerotation", "gamerotation", "nba", "2026-27", "0022600385"),
    ("stats", "boxscoresummaryv3", "boxscoresummaryv3", "nba", "2026-27", "0022600385"),
    ("stats", "boxscorematchupsv3", "boxscorematchupsv3", "nba", "2026-27", "0022600385"),
    ("stats", "leaguedashptdefend", "leaguedashptdefend", "nba", "2026-27", "overall-2026-12-22"),
    *(
        ("stats", "leaguedashptdefend", f"leaguedashptdefend_{m}", "nba", "2026-27", f"{m}-2026-12-22")
        for m in ("three", "rim")
    ),
    ("stats", "commonteamroster", "commonteamroster", "wnba", "2026", "1611661319"),
    ("stats", "leaguestandingsv3", "leaguestandingsv3", "wnba", "2026", "regular-season"),
    ("espn", "scoreboard", "scoreboard", "wnba", "2026", "20260924"),
    ("espn", "summary", "summary", "wnba", "2026", "401736337"),
    ("espn", "teams", "teams", "wnba", "2026", "league"),
    ("espn", "roster", "roster", "wnba", "2026", "17"),
    ("espn", "injuries", "injuries", "wnba", "2026", "league"),
    ("league", "injury_report", "injury_report", "wnba", "2026", "2026-07-27T20-00"),
    ("league", "daily_lineups", "daily_lineups", "nba", "2026-27", "2026-10-29T19"),
    ("espn", "transactions", "transactions", "wnba", "2026", "2026-10-29"),
    ("league", "player_movement", "player_movement", "nba", "2026-27", "2026-10-29"),
    ("league", "referee_assignments", "referee_assignments", "nba", "2026-27", "2026-10-30"),
    ("espn", "fantasy_players", "fantasy_players", "wnba", "2026", "2026-10-30"),
    ("espn", "fantasy_players", "fantasy_players_nba", "nba", "2026-27", "2026-10-30"),
    ("espn", "news", "news", "wnba", "2026", "2026-10-29T21"),
    # the local model's claims (ai/claims.py): one file per source item, written by its checks
    ("ai", "claims", "claims_news", "wnba", "2026", "espn_news-50300001"),
    ("ai", "claims", "claims_injury_note", "wnba", "2026", "espn_injury_note-36901-5f1d2a3b4c6e"),
    ("ai", "claims", "claims_news_shared", "wnba", "2026", "espn_news-50322590"),
    ("ai", "claims", "claims_rss", "wnba", "2026", "rss:sample-desk-983d2e259e454f3b"),
    # an outlet's feed as ingest/rss.py lands it (a made-up outlet and headlines)
    ("rss", "items", "sample_items", "wnba", "2026", "sample-desk.2026-10-27T05"),
    # a YouTube channel's feed and one video's transcript as ingest/youtube.py lands them (a
    # made-up channel, videos and captions), and a claim from a transcript chunk
    ("youtube", "videos", "sample_videos", "wnba", "2026", "sample-channel"),
    ("youtube", "transcripts", "sample_transcript", "wnba", "2026", "sample-channel.vidSAMPLE01"),
    ("ai", "claims", "claims_youtube", "wnba", "2026", "youtube:sample-channel-vidSAMPLE01-t31"),
    ("sleeper", "players", "players", "nba", "2026-27", "2026-10-29"),
    ("sleeper", "trending", "trending", "nba", "2026-27", "2026-10-29T22"),
    ("espn", "prop_bets", "prop_bets", "nba", "2026-27", "401909277-2026-10-30T10"),
    (
        "odds_api",
        "player_props",
        "player_props",
        "nba",
        "2026-27",
        "c1a2b3d4e5f60718293a4b5c6d7e8f90-2026-10-30T10",
    ),
]


def main() -> None:
    out = ROOT / "landing"
    if out.exists():
        shutil.rmtree(out)
    for source, endpoint, fixture, league, season, key in PAYLOADS:
        body = (FIXTURES / source / f"{fixture}.json").read_bytes()
        if source == "espn" and endpoint == "summary":
            key = json.loads(body)["header"]["id"]
        if source == "espn" and endpoint == "roster":
            key = json.loads(body)["team"]["id"]
        rel = landing_key(source, endpoint, league, season, INGEST_DATE, key)  # type: ignore[arg-type]
        target = ROOT / Path(*rel.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        sidecar = Sidecar.for_response(
            url=f"https://example.invalid/{source}/{endpoint}",
            params={},
            status=200,
            body=body,
            fetched_at=FETCHED_AT,
        )
        target.with_suffix(".meta.json").write_text(
            sidecar.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        print("wrote", target.relative_to(ROOT))


if __name__ == "__main__":
    main()
