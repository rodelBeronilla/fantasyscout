# 0034. One naming standard for tables and columns

Date: 2026-12-23
Status: Proposed (the owner asked for a standard; accepted when he approves the pull request)

## Context

The owner asked for a standard syntax, so that a name says what the data is and where it came from. The tables grew one source at a time: a percentage ends in `_percentage`, `_pct` or starts with `percent_`; an average is `avg_`, `average_`, `_average` or `_pg`; the league's player id is `player_id`, `stats_player_id` or `person_id`; and only the SQL says which source a column was read from.

## Options considered

- **Put the source in every column name** (`stats_points`). Rejected: names get long, and most columns have one source. It is kept for the case that needs it, two sources of the same fact side by side.
- **Rename everything at once.** Rejected for now: 142 tables, the site and the notebooks read these names.
- **A rule for every new table, and the old ones brought to it one by one.** Chosen.

## Decision

### Tables

| Layer | Form | Example | Meaning |
| --- | --- | --- | --- |
| bronze | `<source>_<endpoint>[_<measure>]` | `stats_gamerotation` | the file as the source sent it, with the source's own field names |
| silver | `<what one row is>[_<subject>]` | `player_game_stint` | one cleaned table per thing, named for its row |
| gold | `dim_`, `fct_`, `mart_`, `int_` + `<what one row is>[_<subject>]` | `fct_player_game_stint` | what is published: things, events, summaries, steps between |

A table's name starts with what one row is about, from the widest to the narrowest: `player_game` is one row per player and game, `player_game_stint` one per stint within it. Singular words. Every gold table declares its key.

### Columns

`[whose_]<statistic>[_<part>][_<measure>]`, in lower case words joined by `_`.

| Part | Rule | Example |
| --- | --- | --- |
| whose | nothing for the row's own player; else `team_`, `opponent_`, `defender_` | `opponent_points` |
| statistic | written out, never abbreviated, and the same everywhere | `rebounds`, not `reb` |
| part | what portion of it | `field_goals_made`, `rebounds_offensive` |
| measure: total | nothing | `points` |
| measure: rate | `_per_game`, `_per_36`, `_per_100` | `points_per_36` |
| measure: ratio 0 to 1 | `_pct` | `free_throw_pct` |
| measure: part of the team's | `team_share_` before the statistic | `team_share_assists` |
| unit | when it is not a count: `_seconds`, `_miles`, `_inches` (plain `minutes` is minutes) | `stint_seconds` |
| ids | `player_id`, `team_id` and `game_id` are the league's own; another source's id names it | `espn_player_id` |
| yes or no | `is_` or `has_` | `is_starter` |
| time | `_date` is the Eastern game date, `_at` an instant in UTC | `game_date` |
| own bookkeeping | `_sk` a key made here, `_key` a readable key, a leading `_` for the pipeline's columns | `_ingest_date` |

What was only known before the game and what happened in it never share a table without saying so: a column known before tip-off starts with `pregame_`, and one estimated by us with `projected_`.

### Where it came from

Every silver and gold column, keys aside, carries `meta.source` in the model's yml: the `table.column` it is read from (several, separated by commas), or `derived: ` and how it is worked out. Silver points to bronze, which keeps the source's own field names, and bronze's table name is the source and its endpoint. So any number can be followed back to the field the league sent.

### How it is kept

`ops/naming.py` checks the generated schema in the tests. A table that existed before the standard is listed in `ops/naming_legacy.txt`; a table leaves the list when it is brought to the standard, and none is added. What a check cannot judge (whether a word is the right one, or a name states the row's grain) is for whoever approves the change.

## Consequences

- New tables meet the standard from their first pull request, starting with stints, inactives and matchups.
- The player tables are next, `fct_player_game` first. Renaming a published column changes what the site, the notebooks and saved queries read, so each is its own pull request with its readers changed in it.
- Until the list is empty, two spellings of the same thing exist, and the Schema page's descriptions remain the guide for the old ones.
