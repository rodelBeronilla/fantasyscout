# 0033. DuckDB is the main road for the build

Date: 2026-12-23
Status: Accepted (the owner, 2026-12-23)
Supersedes: 0013 (where the nightly build runs) and the "when" of 0032

## Context

ADR 0032 added a second road: when the Databricks SQL warehouse refused to start, the build ran on DuckDB on a GitHub-hosted runner. The warehouse has refused every start since 2026-11-20 ("Cannot create the resource"), so every build since then has taken the second road, after first waiting twenty minutes for the warehouse. The owner's first priority is data that is always up to date, and the build should not depend on a free-tier warehouse starting.

## Options considered

1. **Keep the warehouse first.** Every build waits twenty minutes for a refusal, and an incident stays open.
2. **A paid warehouse.** Money for something a free runner already does.
3. **DuckDB first, the warehouse by hand.**

## Decision

Option 3.

- Every finished Ingest or Backfill starts Build lakehouse, which builds on DuckDB (`build-fallback.yml`, mode `publish`), decides the publish gate and publishes.
- The warehouse builds only when Build lakehouse is run by hand with `warehouse` checked. If it will not start, the same run builds on DuckDB. `ops.fallback carry-back` still copies the ledger rows into the lakehouse first.
- The watchdog no longer starts or probes the warehouse. A stale site starts a new build itself.
- The daily drill that compared the two roads stops: there is no daily warehouse build to compare with. `compare` can still be run by hand after a warehouse build.

## Consequences

- A build starts about twenty minutes sooner.
- Every build is a full build. The evening's light build existed to save warehouse time.
- The raw landing data still lives in the Databricks volume and is read through the Files API, which needs no warehouse. If the Files API stops answering, builds stop. The copy on the home machine (#1149) is what a move would start from.
- The Query, Export and Backfill tools that read the warehouse do not work while it refuses.
- To undo it: revert the change that added this record.
