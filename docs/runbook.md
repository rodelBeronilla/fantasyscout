# Runbook

Operational procedures. Each section is a checklist someone can follow at 3 a.m. Sections marked "phase N" are filled in when that phase lands.

## First deploy

1. In Cloudflare, create an API token (My Profile → API Tokens → Create Custom Token) with:
   - Account → Workers Scripts → Edit
   - Account → Workers R2 Storage → Edit
   - Zone → Workers Routes → Edit, and Zone → DNS → Edit, both limited to the `beronilla.rodeo` zone (the custom domain is created on the first production deploy)
   Note the Account ID from Workers & Pages → Overview.
2. In the GitHub repo, add Actions secrets `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` (Settings → Secrets and variables → Actions). Never put them anywhere else.
3. Enable R2 on the account once (dashboard → R2; it asks for a payment method even though the free tier covers this project). The deploy workflow creates the `fantasyscout-data` bucket itself if it is missing.
4. Preview: push `main` to `preprod` (or run the "Deploy web" workflow on `preprod`). The workflow prints the `workers.dev` URL and smoke-tests `/`.
5. Production: merge to `main`. The first run creates the custom domain `fantasyscout.beronilla.rodeo`; DNS and the certificate can take a minute, which the smoke test waits for.
6. Smoke test by hand:
   ```bash
   curl -sI https://fantasyscout.beronilla.rodeo/ | head -1                      # HTTP/2 200
   curl -s  https://fantasyscout.beronilla.rodeo/ | grep -o 'Build <code[^<]*</code>'
   curl -sI https://fantasyscout.beronilla.rodeo/data/latest.json | head -1      # 404 until the first export
   curl -sI https://fantasyscout.beronilla.rodeo/ | grep -ci content-security-policy   # 1
   ```

## When the site deploys

The "Deploy web" workflow runs when CI has passed on this repository's own push to `main` (production) or `preprod` (preview), and ships the very build CI tested: the `web-dist` and `dbt-docs` artifacts of that CI run, so nothing goes live that CI did not check and nothing is built twice (#312, #502). A push that touched nothing under `web/`, `worker/`, `dbt/` or the deploy workflow is not deployed; a dbt-only change deploys so `/docs/` follows the project (#580). Run it by hand (Actions → Deploy web → Run workflow on a branch) to build and deploy without a CI run. After the deploy, Lighthouse holds the home and Schema pages to a 2 s median LCP and reports Streamers (ADR 0001, addendum of 2026-11-02).

## Roll back a web deploy

Workers keep previous versions. From `worker/` with the token in the environment:

```bash
npx wrangler versions list --env production
npx wrangler rollback --env production      # interactive pick, or pass the version id
```

Rolling back the Worker does not touch R2 data; data rollback is a separate step (the `latest.json` pointer; see "Roll back a data build").

## Environments and pinned actions

Every job that holds the warehouse token or the R2 token runs in the `lakehouse` environment (Ingest, Backfill, Build, Export, Query, Probe), and so does Run the notebooks, which holds the Yahoo client secret for the CI reader key; the deploys run in `preview` and `production`. An Export run that ignores the gate or rolls the site back runs in `lakehouse-override`, which requires the repository owner's approval before it starts (Actions → the run → Review deployments). The environments exist so the secrets can live there rather than at the repository level: moving `DATABRICKS_TOKEN`, `DATABRICKS_HOST`, `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` into `lakehouse` is a settings step for the owner (Settings → Environments → lakehouse → secrets), after which the repository-level copies can go.

The blocks every workflow shares live once, as composite actions under `.github/actions/`: `setup-uv` (uv and the locked environment), `databricks-context` (the workspace origin and the SQL warehouse — the repository variable `DATABRICKS_WAREHOUSE_ID` when set, else the oldest warehouse with a notice if there is more than one), `incident` (the data-incident issue) and `publish-build` (stage, notebooks, extract, promote: the one way a build goes live, used by the nightly build and the hand-run export alike).

Third-party actions are pinned to a commit SHA with the version in a comment; Dependabot (`.github/dependabot.yml`, the `github-actions` group) proposes the bumps and keeps the comments current. The home runner image is pinned by digest (`infra/runner/README.md`, "Update the runner image"); the Lighthouse check pins an exact version.

## A Dependabot lock update that conflicts

Dependabot opens grouped updates weekly (`.github/dependabot.yml`: minor and patch versions grouped per ecosystem, labelled `dependencies` and `release:skip`). When a group's lock-file PR conflicts with the lock on `main` and `@dependabot rebase` does not clear it, re-lock the same packages on `main` in a PR of your own and close Dependabot's in favour of it. #353 did this for #43, Dependabot's `python-minor-patch` group:

1. On a branch from `main`, `uv lock --upgrade-package <name>` for each package the Dependabot PR moves. Leave `pyproject.toml` alone.
2. Read each package's changelog and say in the PR what it changes for this project.
3. `uv sync --all-groups` and `uv run fs-dev check`. When a dbt package moved, also run `dbt build --target duckdb`.
4. Open the PR with a before-and-after table of the versions and the `release:skip` label, and say which Dependabot PR it supersedes.
5. Close the Dependabot PR with a comment that points to the new PR. Closing a grouped PR does not make Dependabot ignore those versions in the future.

## Secrets: inventory and rotation

Every credential the pipeline holds, who reads it, and how to replace it. Values live only in GitHub Actions secrets (repository or `lakehouse` environment) and, for the Worker, in its own secrets set by the deploy. "Set" is when the GitHub secret was last written (`gh secret list`); the provider holds the expiry. The Probe sources workflow runs every Monday and on demand, and checks the league API, ESPN, the Databricks workspace and Cloudflare R2 with these credentials. A quarterly issue ("Quarterly secret review") walks this table.

| Secret | Read by | Scope | Where | Set | Expires | Check | When it fails |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `DATABRICKS_TOKEN` | build, export, query, watchdog, probe; ingest and backfill as the last fallback | the owner's personal access token: everything the owner can do | repository | 2026-10-27 | at creation (Databricks: Settings → Developer → Access tokens) | Probe sources (`databricks`), the watchdog's warehouse probe | HTTP 401/403 at the first warehouse call; the build fails at dbt |
| `DATABRICKS_HOST` | the same | the workspace URL (not secret, kept with the token) | repository | 2026-10-27 | never | Probe sources | DNS or 404 at the first call |
| `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET` | ingest, backfill | the `fantasyscout-ingest` service principal: write the landing volume, read the indexes | `lakehouse` environment | 2026-11-01 | up to two years after creation (the secret's lifetime in the workspace UI) | an Ingest run (the token exchange logs its expiry) | "token endpoint answered 401" in the Land step |
| `DATABRICKS_INGEST_TOKEN` (optional) | ingest, backfill, when the two above are unset | a token for the same principal | repository | not set | at creation | an Ingest run | the jobs fall back to `DATABRICKS_TOKEN` |
| `CLOUDFLARE_API_TOKEN` | build, export (R2 objects), deploy (Workers, routes, DNS) | Workers, R2, Routes and DNS edit on the zone (#425 splits it) | repository | 2026-10-27 | at creation (Cloudflare: My Profile → API Tokens) | Probe sources (`cloudflare r2`), a Deploy web run | "could not write …: HTTP 403" at the export, or wrangler 10000 at the deploy |
| `CLOUDFLARE_ACCOUNT_ID` | the same | the account id (not secret) | repository | 2026-10-27 | never | the same | the same |
| `YAHOO_CLIENT_ID`, `YAHOO_CLIENT_SECRET` | deploy (to the Worker: Yahoo sign-in, the owner cookie, the cookie key); build, export, notebooks (the private tables' reader key, derived from the secret) | the Yahoo app | repository; Worker secrets | 2026-10-29 | never | the SQL page's owner sign-in; a build's notebooks step reading private tables | the notebooks fail with 401 on private tables; the owner sign-in fails |
| `OWNER_YAHOO_GUID` | deploy (to the Worker) | which Yahoo account is the owner (not a credential) | repository; Worker | 2026-10-29 | never | the owner sign-in | the owner is shown their own id and not signed in |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | build (the League Pulse sheet push) | a service account key with the Sheets API; Editor on that one sheet only | repository | 2026-10-28 | never (Google keys do not expire unless the project's policy says so) | a full build's "Push the extract" step | that step fails; the sheet keeps the last extract |
| `ODDS_API_KEY` (optional) | ingest (player props) | The Odds API key | repository | not set | at the provider | an Ingest run's reports job | props are skipped, "unconfigured" on Data Health |

**Rotate one** (the same five steps for each; the row says where):

1. Create the new value at the provider: the Databricks token or the principal's OAuth secret (workspace UI), a Cloudflare token with the same permissions (My Profile → API Tokens → Roll, or a new token), a new key for the Google service account (IAM → Service accounts → Keys), a new Yahoo client secret (the Yahoo developer app).
2. Update the GitHub secret in the same place it is now (repository, or the `lakehouse` environment). Never paste a value into an issue, a PR or a chat.
3. Prove it: run Probe sources by hand (Databricks, Cloudflare); for the Yahoo or Cloudflare deploy values, run Deploy web; for the Google key, run Build lakehouse or wait for the morning's full build.
4. Revoke the old value at the provider.
5. Check the next scheduled run of each consumer in the row is green.

Rotating `YAHOO_CLIENT_SECRET` also rotates the private tables' reader key and signs every browser out (see "The owner's sign-in (private tables)" above); deploy first, then the next build reads with the new key.

**Blast radius.** `DATABRICKS_TOKEN` is the owner's own token: whoever holds it can do anything the owner can in the workspace (#424 moves the build to a principal). `CLOUDFLARE_API_TOKEN` can change the Worker and the zone's DNS as well as the data (#425 splits it). The ingest principal can only write landed files. The Google key can edit only the League Pulse sheet. The Yahoo secret can impersonate the app at Yahoo and derive the private-table reader key (#429 gives the jobs a key of their own).

## The ingest's own credential

The ingest and backfill jobs only ever write landed files (and read the landing indexes); the build, the export and the query need the SQL warehouse. The stats jobs also run on the home runners, the one place with residential egress, so the credential they hold should be able to do nothing else. They therefore run as a service principal that holds the landing grants and nothing more, with an OAuth secret made in the workspace UI: the job exchanges `DATABRICKS_CLIENT_ID` and `DATABRICKS_CLIENT_SECRET` for a one-hour access token at the workspace's token endpoint and renews it before it expires, so a backfill that runs for hours keeps going (`ingest.store.ClientCredentials`). While the two are unset the jobs fall back to `DATABRICKS_INGEST_TOKEN`, then to `DATABRICKS_TOKEN`. To set it up, in the workspace:

1. Create a service principal (Settings → Identity and access → Service principals), for example `fantasyscout-ingest`, and copy its **Application ID** (a UUID, on the principal's Configurations tab). Unity Catalog names a service principal by that id, never by its display name: a grant to the name fails with `PRINCIPAL_DOES_NOT_EXIST`.
2. Grant it what the landing needs and nothing more, as the owner in the SQL editor, with the id inside backticks: `GRANT USE CATALOG ON CATALOG fantasyscout TO `<application-id>``, `GRANT USE SCHEMA ON SCHEMA fantasyscout.raw TO `<application-id>``, `GRANT READ VOLUME, WRITE VOLUME ON VOLUME fantasyscout.raw.landing TO `<application-id>``. Check with `SHOW GRANTS `<application-id>` ON VOLUME fantasyscout.raw.landing`. No warehouse access, no other schema.
3. On the principal's **Secrets** tab, Generate secret. The dialog shows the **Client ID** (the same UUID) and the **Secret**, the secret once only.
4. GitHub → Settings → Environments → `lakehouse` → add the environment secrets `DATABRICKS_CLIENT_ID` and `DATABRICKS_CLIENT_SECRET` with those two values. Run Ingest by hand and check the Land step is green: the job exchanges the two for an access token before it lands anything, so a green Land step is the proof (a wrong pair fails there with the token endpoint's 401).
5. To rotate: generate a new secret on the same tab, update the GitHub secret, delete the old secret in the workspace. Nothing expires on a schedule.

The token path is still there for a workspace where OAuth secrets cannot be made: `bash infra/databricks/ingest-token.sh` applies the grants above, mints a 90-day token on behalf of the principal (`POST /api/2.0/token-management/on-behalf-of/tokens`, as a workspace admin) and puts it straight into the `lakehouse` environment secret `DATABRICKS_INGEST_TOKEN` with `gh`, never printing it; rotating it is the same script again.

Workload identity federation (no secret at all) would be better still; whether Free Edition supports it is unverified, and the principal above is the step that does not depend on that.

## The owner's sign-in (private tables)

The Parquet tables, and so the SQL console, are private to the site's owner (ADR 0008). The owner signs in with their Yahoo account through the Yahoo app (`YAHOO_CLIENT_ID` and `YAHOO_CLIENT_SECRET`), using OpenID, which names the account (ADR 0008 addendum).

1. Open `/sql/` and choose **Sign in with Yahoo**. Until the owner is named, the page shows the account's id.
2. Save that id as the Actions secret `OWNER_YAHOO_GUID`. (A repository variable of that name is no longer read: the deploy passed it with `--var`, which prints it in the log.)
3. Re-run Deploy web, then sign in again.

The nightly notebooks and the Tableau extract read the tables with a key derived from `YAHOO_CLIENT_SECRET`. Rotating the client secret in the Yahoo app (update the Actions secret, then re-run Deploy web) rotates that key and signs every browser out.

## Turn on the Yahoo league import

The League page can import an NBA league from Yahoo once the Worker has a Yahoo app's credentials (ADR 0007).

1. At developer.yahoo.com/apps, create an app with:
   - **Application type:** web application.
   - **Redirect URI:** `https://fantasyscout.beronilla.rodeo/auth/yahoo/callback`.
   - **API permissions:** Fantasy Sports, read.
2. Add its client id and client secret as the Actions secrets `YAHOO_CLIENT_ID` and `YAHOO_CLIENT_SECRET`.
3. Re-run the latest Deploy web run on main. The step "Give the Worker the Yahoo app's credentials" copies them into the Worker, and `/api/yahoo/status` should report `"configured":true`.
4. On the League page (NBA), sign in with Yahoo and import a league.

**Yahoo has to approve the app first.** Since July 2026, Yahoo gates the Fantasy Sports API behind an access program. Until an app is approved, sign-in works, but every Fantasy request answers 403 "This application is not authorized to perform this action", which the League page shows.

To get access:
1. Apply at https://sports.yahoo.com/developer/access/ with the app's App ID.
2. Sign the API access agreement Yahoo sends through DocuSign.
3. Submit the app's Client ID at https://sports.yahoo.com/developer/application-confirmation/.

Until then the import stays parked: the League page shows it as coming soon and the Worker keeps its Yahoo routes closed. Once Yahoo approves, set the repository variable `YAHOO_IMPORT` to `on` (Settings, then Secrets and variables, then Actions, then Variables) and re-run Deploy web on main.

Some approved apps only worked once they were recreated after approval. If so, put the new app's Client ID and Client Secret in the two secrets, re-run Deploy web, then sign out of Yahoo on the League page and sign in again. The old sign-in is tied to the old app.

To turn it off, delete the two secrets and remove them from the Worker (`wrangler secret delete YAHOO_CLIENT_ID --env production`, and the same for the secret). Rotating the client secret signs everyone out.

## Turn on The Odds API prop lines

Player prop lines are a private model input (ADR 0008 addendum). DraftKings' lines through ESPN land with every reports run and need nothing. The Odds API adds the other US bookmakers:

1. Create a key at the-odds-api.com.
2. Save it as the Actions secret `ODDS_API_KEY`. The reports job in Ingest passes it to `fs-ingest land reports`. Until it is set, that source is logged as skipped and the run does not fail.
3. Watch the credits in the run log (`odds api <league> <event>: cost 7, used ..., remaining ...`). Each event in the next 36 hours costs up to seven credits per run, one per market returned, and the run stops calling when fewer credits remain than one call costs.

To turn it off, delete the secret.

## Run the checks locally

See `CONTRIBUTING.md`. On Windows, Worker tests need the Visual C++ Redistributable for workerd; otherwise run them in a Linux container (the slim image lacks the CA certificates workerd needs):

```bash
docker run --rm -v "C:\path\to\fantasyscout:/repo:ro" -w /w node:24-bookworm bash -c \
  'mkdir -p /w/web && cp -r /repo/web/dist /w/web/dist && cp -r /repo/worker /w/worker && cd /w/worker && rm -rf node_modules && npm ci && npm test'
```

## One-time: create the catalog (Free Edition)

Free Edition refuses to create a catalog through the REST API unless a storage location is given, and custom locations are not allowed; the UI can create one on Default Storage. Once, in the workspace: **Catalog → Create catalog → name `fantasyscout` → Default storage → Create**. Everything below the catalog (the `raw` schema, the `landing` volume, later the bronze/silver/gold/ops schemas) is created by the code.

## Run an ingest by hand

The scheduled run keeps one process against each host: the stats jobs are one per league (two hosts, two home runners), the ESPN job runs its two leagues one after the other, and the reports job, whose feeds also read ESPN, waits for the ESPN job. A hand run with `league: both` does the same.

From the repo, with `DATABRICKS_HOST` and `DATABRICKS_TOKEN` in the environment for the volume backend (omit `--backend volume` to land under `./landing/` locally):

```bash
uv run fs-ingest land espn  --league wnba --backend volume                    # last 7 days
uv run fs-ingest land stats --league nba  --since 2026-10-21 --until 2026-10-27 --backend volume
uv run fs-ingest land stats --league wnba --dry-run                           # print the plan only
```

Every landed payload's sidecar (`<key>.meta.json`) records the request's latency, the attempts it took and the run id that made it, so a slow or flaky endpoint can be read off the volume (`select * from read_json('.../landing/stats/boxscoretraditionalv3/nba/*/*/*.meta.json')` in the SQL console works on the sample). Every run writes `landing/_ops/ingest_log/<date>/<source>-<league>-<season>-<run_id>.json` with counts and the list of failed requests. The process exits non-zero when any request failed, but everything that did land stays landed.

The stats API only answers from a residential address (ADR 0002), so run `land stats` from the home machine or the self-hosted runner, never from a cloud runner. The runner itself (start, re-register, remove) is documented in `infra/runner/README.md`.

## Backfill

One season at a time, oldest first, from a residential address. Each command is idempotent: a payload already landed with the same hash is not written twice, so an interrupted backfill is simply re-run.

```bash
for season in 2018 2019 2020 2021 2022 2023 2024 2025 2026; do
  uv run fs-ingest land stats --league wnba --season "$season" --since "$season-05-01" --until "$season-10-31" --backend volume
  uv run fs-ingest land stats --league wnba --season "$season" --season-type Playoffs --since "$season-09-01" --until "$season-10-31" --backend volume
done
uv run fs-ingest land stats --league nba --season 2023-24 --since 2023-10-24 --until 2024-06-30 --backend volume
```

Backfills pass `--shots team-season`: the shot chart endpoint returns a whole season for one team in one request, so shots cost one call per team instead of one per game (the payload shape is identical; silver keeps the latest landing per shot). The advanced box line comes from the season-level `playergamelogs` endpoint, one request per season, so each game costs two calls (traditional box score, play-by-play). A WNBA season is then about 240 games × 2 endpoints plus a few dozen season and team calls at roughly 2.3 s per request, about 20 minutes; an NBA season about 1.7 hours (ADR 0004). That 2.3 s is the mandatory pacing gap, not upload time (measured 2026-10-27: overlapping uploads with the gap changed nothing); the only way to go faster is to run the two leagues at once, which the workflow does. NBA backfills also land player tracking and hustle by game date, six calls per date: about 1,350 more calls a season (regular season and playoffs), about 50 minutes (ADR 0004, 2026-10-30 addendum).

### The season's draft order (#847)

The board's market prior (ADR 0020) reads each season's ESPN draft order from `fantasy_adp`. The morning ESPN ingest lands the season being played once, on the first run whose scoreboards, up to tomorrow's, hold a regular-season game: the eve of opening night, or the first run after it. Point-in-time builds see it from the day before the first game, whenever it landed. A full refresh does not replace it. To land it now, run Ingest with source `market` and the league; add `full_refresh` only to replace one that landed wrong. Past seasons stay with Backfill's `market` source.

## Export and rollback

Every passing nightly build publishes a data build to the `fantasyscout-data` bucket: `builds/<build_id>/` holds the Parquet and JSON files, the per-player files and `manifest.json`; `latest.json` at the root points at the current build and `builds.json` lists the seven kept. The site reads `latest.json` first, so a build is only visible once every file is up. The nightly build stages a build, adds the notebooks and the Tableau extract to it, then promotes it (`builds.json`, then `latest.json`). To publish by hand, roll back, release a rollback or list what is served, run the "Export data" workflow with `build`, `rollback`, `unpin` or `list`. A hand-made `build` checks the latest publish gate first and refuses when it did not pass; set `ignore_gate` only in an emergency. A rollback pins the site until `unpin` (see "Roll back a data build"). Locally, `uv run fs-export build --engine duckdb --store local --out web/public/data` writes the same layout under the dev server's `/data/`.

## Chronic warnings

A warn-severity check publishes the build: it shows in the build log and on Data Health and opens nothing. A check that warns in each of the last five builds opens the "Build warnings that persist" issue (P2, `area:quality`), naming the checks and the most rows each returned; the first build in which none of them warns closes it (`ops/chronic.py`, run after the gate). For each check, either fix what it found or, when the check itself is wrong (a retired feed, a threshold that does not fit the data), retune the check; leaving a chronic warning in place teaches everyone to ignore the issue. The "Query the lakehouse" workflow with table `ops.test_results`, where `severity = 'warn'`, ordered by `run_at desc`, shows the history.

## Rerun the notebooks or the sheet push

A build that went live without its notebooks, its Tableau extract or the Google Sheet push says so in its incident ("Build failure: notebooks", "Build failure: Tableau extract", "Build failure: sheet push"; P2, because the data itself is live). Neither needs a rebuild:

- **The notebooks**: Actions, then Export data, then Run workflow with action `notebooks`. It runs the seven notebooks against the live build (or the build named in "to_build"), four at a time, and attaches the pages and findings to that build, as the publish does. The Notebooks page shows them within a minute.
- **The extract and the sheet**: action `sheets`. It rebuilds the three CSV files from the live build, attaches them under the build's `tableau/`, and pushes them into the League Pulse sheet. Tableau Public picks the sheet up within a day.

When the rerun fails the same way, the cause is not a flaky moment:

- The sheet push needs the repository variable `TABLEAU_SHEET_ID` and the secret `GOOGLE_SERVICE_ACCOUNT_JSON`. A 403 means the sheet is no longer shared with the service account's address (share it again, as editor). A 401 or "invalid_grant" means the key was revoked or rotated: make a new key for the same service account in the Google Cloud console and replace the secret (Secrets: inventory and rotation).
- A notebook that fails on the live build fails in CI's notebook step too, against the sample, once a pull request touches it; the run's log names the notebook and its first error.

## Build cancelled mid-way

An export stages a build before it goes live: it records the build in the bucket's root `staging.json`, writes the build's key list, uploads the files and writes the manifest last; promotion takes the build off `staging.json`. A job cancelled or failed in between leaves a staged build nothing points at. It is never served (only `latest.json` makes a build live) and a rollback refuses it (no manifest, or never promoted). The prune that every promotion runs deletes a staged build that is still unpromoted after two days, with every file its key list names. Folders left behind before these records existed are listed by the Export data workflow's `orphans` action (`uv run fs-export orphans --store r2`) and removed by `delete-orphans`; a folder that `builds.json`, `latest.json` or `staging.json` names is never touched.

## Warehouse refuses statements

The lakehouse answers every SQL Statement API call with HTTP 400 "The request could not be processed by the warehouse." It happened on 2026-11-01 (issue #366): the afternoon build had used the warehouse, then a hand export failed three times and two queries the same way, and the warehouse answered again by itself after a few hours. Every statement the pipeline submits (the gate, the summary queries and the export's reads) retries a refused submission eight times over about five minutes (5, 10, 20, 30 seconds, then four times a minute; `export/source.py`), so a warehouse that is waking up, or refuses for a few minutes, is covered; one that refuses for longer is not.

Who notices: the watchdog runs one statement every six hours and opens "Warehouse refuses statements" when it does not run; a hand export opens "Export failure"; the build fails at its "Start the SQL warehouse and wait for it" step, which polls the warehouse until it is running and retries a refused start for twenty minutes, printing each refusal's reason (#782). A Query run goes red (`--strict`) but opens nothing, since a typo looks the same from outside.

What to do, in order:

1. Open the workspace → SQL Warehouses. A warehouse that is **Stopped** should start itself on the next statement; click Start and run the Query workflow (table `ops.publish_gate`, limit 1). A warehouse in an error state, or missing, is recreated: Create SQL warehouse, serverless, the smallest size, auto stop at 10 minutes.
2. Set the repository variable `DATABRICKS_WAREHOUSE_ID` to the warehouse's id (Connection details → the end of the HTTP path), so the workflows stop picking the oldest warehouse in the workspace.
3. Run the Query workflow again; green closes the watchdog's incident on its next run. Then run Build lakehouse by hand if a nightly build was missed, or Export with `build` to publish what the last passing gate produced.

Since #989 a warehouse that will not start no longer stops the site: the build's fallback job publishes from DuckDB (next section), and its incident is titled "Build failure: warehouse". The steps above still bring the warehouse back; until then, the fallback publishes after every ingest.

## Fallback build on DuckDB

When Build lakehouse's "Start the SQL warehouse and wait for it" step fails (or the workspace cannot be resolved), the same run's **Build fallback** job builds the site on DuckDB on a GitHub-hosted runner and publishes it through the same gate (ADR 0032, `.github/workflows/build-fallback.yml`):

1. Mirror every season of the landing volume and the run logs under `landing/_ops/` through the Files API, which spends no warehouse time (`uv run python -m ops.landing_sync --league nba --league wnba --season all --ops --no-sidecars --out landing`). The step logs `df` before and after; the first full mirror was 10.3 GB in 25 minutes and left 77 GB free.
2. Seed the ledgers a rebuild cannot recreate (`gold.fct_board_history`, `ops.test_results`, `ops.publish_gate`, `ops.build_log`) from the newest published build, plus the fallback's own build log rows kept in the volume (`uv run python -m ops.fallback seed --duckdb dbt/fantasyscout.duckdb --landing landing`).
3. Run `dbt build --target duckdb` with every check, quality included, then the gate (`ops.results --engine duckdb`). Only a passing gate publishes: stage, notebooks, extract and promote, as on the warehouse road (`publish-build`, `engine: duckdb`).
4. Record the run in the volume (`ops.build_log --engine duckdb --volume`), since the DuckDB file goes with the runner.

Data Health says which road built the live build ("Built by"), and the Build runs table marks a fallback run. A failed fallback opens "Fallback build failure"; the warehouse's own "Build failure: warehouse" stays open until a warehouse build passes.

When the warehouse answers again, its build runs "Carry the fallback's ledger rows back" before dbt (`uv run python -m ops.fallback carry-back`). It copies the newest fallback build's ledgers to `landing/_recover/fallback/<build id>/` and inserts only the rows the lakehouse lacks, so the board history keeps the days the fallback published. A failed carry-back is named in the build's incident and tried again by the next build. It must succeed while the fallback build is still among the seven kept; after that, insert its days by hand from a copy of the build ("Fill a hole in the board ledger").

**The daily drill** proves the two roads agree. Every day at 13:23 UTC, Build fallback runs in `compare` mode when the newest published build is the warehouse's and under eight hours old. It builds the same road, exports to the runner without publishing, and compares the result with that build (`uv run python -m ops.fallback compare --candidate site`). Every table's row count must match, and every numeric column of `gold.mart_board` must agree to 1e-9, the walk-forward check's tolerance. The ledgers each road adds its own run to are listed but not judged. The run's summary has the table. A disagreement is a warning on the run and a table in its summary; it opens no incident (#995 tracks the known differences). Run it by hand from the Actions tab (Build fallback, mode `compare`, or `dry-run` to print without judging). Neither mode publishes. `uv run python -m ops.fallback newest` names the newest published build and its engine.

**A deliberate drill** proves the road publishes. Run Build lakehouse by hand with `fallback_drill` checked, in quiet hours (after the late reports run, before the morning ingest). It skips the warehouse and publishes from the Build fallback job, and the Health page's "Built by" line names the DuckDB road. The next normal build runs on the warehouse, carries the drill's ledger rows back, and publishes over it.

Nothing on this road becomes a workflow artifact: the mirror and the exported files hold source text, so the mirror is deleted after dbt and the drill's export stays on the runner.

## Query the lakehouse

The "Query the lakehouse" workflow (Actions → Query the lakehouse) runs one `select` against a table and prints the rows into the job log: inputs `table` (`ops.publish_gate`, `ops.reconciliation_summary`, any gold or ops table), `columns`, `where` (SQL without the keyword), `order_by`, `limit`. It runs in the `lakehouse` environment with the owner's token. A statement the warehouse refuses is retried for about five minutes (5, 10, 20, 30 s, then four times a minute; #402); a query that still did not run fails the job (`ops.summary --strict`) with the API's message as an annotation, so a red run means the warehouse or the SQL, never a silent empty result. The nightly build's own report step uses the same module without `--strict`, so a missing ops table never fails a build.

## Incident issues

A failed job opens (or updates) a `data-incident` issue and the next passing run of the same job closes it. The title says which job, and the title routes the issue: ingest and backfill failures carry `area:ingest` and point at "Rerun a day" and "Replay failed fetches"; a build failure is titled by its first failed step ("Build failure: dbt build", "Build failure: export", "Build failure: sheet push"): the dbt build and the gate carry `area:lakehouse` and point at the publish gate section, the export and the promotion `area:ops` and "Export and rollback", and a step after the promotion (notebooks, the Tableau extract, the sheet push) opens at P2, because the new data is already live; the next passing build closes every open "Build failure" incident; a stale site (the watchdog) or a cancelled ingest carries `area:ops`. Issues are assigned to the repository owner; the `INCIDENT_ASSIGNEE` environment variable on a Report step names someone else (empty assigns nobody), and `AREA` / `PRIORITY` override the labels. An ingest run that GitHub cancelled or timed out (a self-hosted job queued for a day without a runner, or a pending job cancelled when a backfill and the daily ingest queued for the same stats host) still triggers a build of what landed; only when that build does not complete either does the Build workflow open an "Ingest cancelled: no build ran" incident.

## Rerun a day

A run's date is the leagues' date, Eastern time: the payloads land under it, the default window ends on it, and every key that names a day uses it. A run after 8 pm Eastern, when the UTC date has already turned, still belongs to the evening (`ingest.landing.eastern_today`).

When an incident issue names a failed run:

1. Open the run link in the issue and read the `failed <endpoint>/<key>` lines.
2. Re-run the same window; keys already landed are skipped, failed ones are fetched again:
   ```bash
   uv run fs-ingest land <source> --league <league> --since <date> --until <date> --backend volume
   ```
3. If a single payload is corrupt rather than missing, re-run with `--full-refresh` for that one day.
4. The next passing scheduled run closes the incident issue automatically.

A run that is cut short (a job timeout, a cancelled job, a runner restart) keeps what it landed: the per-scope indexes (`_index.json`) are written every 25 landings and once more when the run ends, however it ends, so the next run re-fetches at most the last few requests rather than the whole window.

## Late corrections: settling and the resettle sweep

A game's payloads (box scores, play-by-play, shot chart; ESPN's summary) are **settled** once landed two days after the game, and left alone after that. Two things keep that honest. A payload the ingestor found half-written (`ingest/complete.py`: a box score missing a team's players, a play-by-play without its closing action, an ESPN summary whose box score has no statistics yet) is flagged `complete: false` in the landing index and fetched again on every run until a whole one lands. And the leagues post stat corrections later than two days. The season game log is landed again every run, so it has a correction the day it is posted; a settled box score does not, and the player rows stop adding up to the team row (`assert_box_closure` closes the publish gate, and its `differs` column names the stat). The stats ingestor closes that gap by itself: every run it adds up each landed box score of the last 14 days (`CORRECTION_DAYS`) against the game log, and fetches a game's payloads again, at most once a day, when a counting stat differs; the run log says `corrections stats <league> <season>: N games ...` with the game ids. For anything older, or to sweep without waiting for a difference, run Ingest with `resettle_days` (or `fs-ingest land stats --resettle-days 14 ...`) to fetch the game payloads of the last N days again, settled or not; unchanged payloads land no new file, so the sweep costs requests, not storage.

## Landing index corrupted or stale

Each endpoint's landing folder for a league-season carries `_index.json`: key → the payload's path, hash, size, the date it landed and the date it was last checked. The index is what makes a rerun idempotent (`has_landed`, `already_landed_today`). Two things can go wrong with it:

- **Unreadable** (a write cut off midway, a hand edit): the run prints `warning: ... is not readable; treating it as empty`, fetches the window as if nothing had landed, and rewrites the index whole at the end. Nothing to do unless the re-fetch is too expensive; then rebuild first.
- **Stale** (a key present whose payload is gone, or a payload present that the index does not know): the first is skipped forever, the second re-fetched forever. Rebuild.

To rebuild, from the sidecars next to the payloads (no fetch):

```
uv run fs-ingest reindex --source stats --endpoint leaguegamelog --league nba --season 2026-27 --backend volume
```

It lists the scope's folder, reads every `*.meta.json`, keeps the newest landing of each key, and writes `_index.json`. Locally, `--backend local --root <landing root>` does the same on disk. Sidecars written before the `key` field existed are indexed under the file's name, which equals the key except for the rare key with path-unsafe characters.

## Replay failed fetches

`ops.fetch_failures` names every request a run could not land (Data Health, "Failed fetches"; `select * from fantasyscout.ops.fetch_failures order by started_at desc`). Redo exactly those keys, not the whole window:

```bash
# the failed and missing keys of one run, from its run log (the path is in the incident's log tail)
uv run fs-ingest land stats --league wnba --backend volume --from-run-log landing/_ops/ingest_log/2026-10-27/stats-wnba-2026-<run_id>.json
# or by hand: an endpoint, or an endpoint and key, repeatable
uv run fs-ingest land espn --league nba --backend volume --only summary:401736812 --only injuries
```

From the Actions tab, run Ingest with the `only` input (space-separated). The run still makes the requests it plans from (the game log and the player directory; a day's scoreboard and the teams list), skips everything else, and lands only what matches; a same-day key that already landed is not fetched again. `--only` and `--from-run-log` apply to the stats and espn sources; the reports feeds are a minute's work to rerun whole.

## When a source changes shape

The league stats API's `resultSets` are read by header name (`dbt/macros/stats.sql`: `stats_headers`, `stats_row_values`, `stats_cell`), not by position, so a column the API inserts changes nothing in bronze; a column it renames or removes comes through as null: the silver `not_null` tests name a key, and for a counting stat the box arithmetic and closure checks (`assert_box_arithmetic`, `assert_box_closure`) fail on the first played row that carries a null, naming the player-game. For the ESPN and league JSON feeds, which are read by key, the same holds.

Landed payloads are raw, so a shape change breaks bronze parsing, not landing.

1. Compare a fresh payload with the fixture in `tests/fixtures/<source>/<endpoint>.json`.
2. Re-record the fixture from a residential address: land the one request locally, for example `uv run fs-ingest land stats --league nba --only leaguegamelog --backend local --root landing-local`, copy the payload it wrote under `landing-local/` over `tests/fixtures/<source>/<endpoint>.json`, trim it to a few rows, and update the parser and its tests.
3. If an endpoint disappeared, mark it in the planner and open an ADR if a replacement endpoint changes the data model.

## Build the lakehouse by hand

The "Build lakehouse" workflow runs `dbt build` on Databricks after every successful ingest and by hand (Actions → Build lakehouse → Run workflow; tick "full refresh" to rebuild incremental models). Locally, against the SQL warehouse:

```bash
export DBT_TARGET=databricks DATABRICKS_TOKEN=...
export DBT_DATABRICKS_HOST=<workspace-host without https://>
export DBT_DATABRICKS_HTTP_PATH=/sql/1.0/warehouses/<id>     # GET /api/2.0/sql/warehouses
cd dbt && DBT_PROFILES_DIR=. uv run dbt build --target databricks   # the profile sits in dbt/, so the path is relative to it
```

Bronze models are append-only and incremental on `_ingest_date`; a full refresh re-reads every landed file. Silver models rebuild from bronze each run and keep the latest landing per natural key. A feed the ingest re-lands whole every day (game logs, standings, schedule, directory, rosters) is read through `latest_snapshot()`, the newest landing per request key, before that (ADR 0004, 2026-11-01 addendum). The play-by-play chain (`events`, `shots`, `event_lineups`, and gold's `fct_event` and `fct_shot`) is the exception: it is incremental by game. A run recomputes the games with a landing on or after the table's newest landing and replaces their rows (`dbt/macros/incremental.sql`); the games nothing landed for are not read. A game a landing was pruned or corrected for is only re-read when it lands again, or on a full refresh, which rebuilds the chain from every landed file.

The evening ingest (23:00 UTC) lands the injury reports and the other evening feeds only, and the build it triggers is a **light build**: the Ingest run leaves an `ingest-plan` artifact naming what it landed, and Build selects `tag:feed_reports+ path:models/ops`, those feeds' bronze models and everything downstream of them (the board and streamers included) plus the ops tables, without the unit tests (dbt reads a unit test's input columns off the input's table, which a light build need not have built; every pull request's CI and every full build run them, #956). Every quality check still runs before the gate, and the export and promote are full. The notebooks and the Tableau extract are not rerun: `fs-export carry-forward` copies them from the newest earlier build that has them, and their `index.json` names that build (`carried_from`), so the Notebooks and Dashboards pages keep them and say which build rendered them. The Google Sheet is pushed only from a fresh extract. A build run by hand, or after an ingest without the artifact, is a full build.

**A pull request that adds a model needs one full build after it merges.** Until a full build runs, the lakehouse has no table for the new model, and a light build that reads it fails at the gate (#922). CI's "A light build reads no model this change adds" step (`uv run python -m ops.light_build check --base origin/main`) fails a pull request whose new model or seed a light build reads without building: merge the new model on its own first, run Build lakehouse by hand (a full build), then the change that reads it. A new model nothing in the light selection reads passes, but still has no table, and no data on the site, until the next full build.

## Quality checks, results table and the publish gate

Every build writes one row per model and test to `ops.test_results` (check, model, severity, status, failing rows, run id) and one row to `ops.publish_gate`. The gate passes only when no error-severity check failed and no model errored; warn-severity failures publish and are reported. In the Build lakehouse workflow a blocked gate fails the run and opens or updates the "Build failure" incident issue; the next passing build closes it.

```sql
-- what blocked the last build?
select run_at, passed, reason from fantasyscout.ops.publish_gate order by run_at desc limit 5;
select check_name, model, severity, status, failures
from fantasyscout.ops.test_results where run_id = '<run_id>' and status <> 'pass';
```

Severities follow the spec: keys, arithmetic, box-score closure (except turnovers, see ADR 0003; up to ten team-games that do not add up warn and publish, more block, #1182), in-season freshness and completeness are errors (`assert_freshness_in_season` for the games in gold; `assert_core_feeds_fresh` for a core source feed stale by more than two days past its allowance, `ops.feed_freshness.is_core`); minutes closure, event-to-box agreement, shot location sanity, team turnovers and ingest volume anomalies (per source and league, and per endpoint in `ops.ingest_endpoint_volume`, so one endpoint that stops landing warns even when the source total barely moves) are warnings.

Every build also writes one row to `ops.build_log` from its Report step: the GitHub run and the ingest run that triggered it, the dbt invocation and its gate, the export's build id, the selector of a light build, each step's outcome and duration and how long the job queued for a runner (from the Actions API), and the rows per table the build published (from its manifest). The same facts go to the run's step summary, and Data Health lists the recent runs.

```sql
-- how long do builds take, and how long do they wait for a runner?
select finished_at, event, light, gate_passed, queue_seconds / 60 as queued_min, build_seconds / 60 as dbt_min, total_seconds / 60 as total_min
from fantasyscout.ops.build_log order by finished_at desc limit 20;
```

A build run by hand with a `select` input builds only those nodes, so dbt runs only their tests. The workflow then runs every `tag:quality` check as well (into `dbt/target/quality`), and the gate reads both result sets, so a selected build is judged against the whole lakehouse before anything is published; its `publish_gate.reason` starts with `selected build (<selector>)`.

The gate step also prints up to ten failing rows of every failed check (`--sample-failures N`, 0 disables), re-running the check's compiled query with a limit, and the incident comment carries that tail, so an incident names the rows, not only the count.

## Reconciliation review

`select * from fantasyscout.ops.reconciliation_summary order by league, season` shows how much of each season ESPN covers and how the two sources agree; `warn_crosswalk_coverage` flags a season under 99% matched, and `warn_reconciliation_conflicts` one where more than 0.5% of the matched player-games disagree (both bounds are `vars.quality_thresholds` in `dbt_project.yml`). `select * from fantasyscout.silver.player_xwalk_review order by games desc` lists the players the crosswalk could not pair with the closest candidate on the same team. When the candidate is the same person (a nickname, a marriage, a transliteration), add a row to `dbt/seeds/player_id_overrides.csv` (league, stats id, ESPN id, reason) and open a PR; the next build pairs every game of theirs retroactively. When a whole team is unmatched, check `silver.team_xwalk` first: a renamed team needs its nickname in `team_reference.csv`. `select stat, count(*) from fantasyscout.ops.reconciliation group by 1 order by 2 desc` shows which values the sources disagree on most; a sudden rise usually means one source changed shape.

## Chaos drill

Prove the gate and the incident path on demand, without touching data: run the Build lakehouse workflow with the `chaos` input ticked. The `chaos_deliberate_failure` check fails at error severity, the gate blocks, the run fails and an incident issue opens. Run the workflow again without the input; the gate passes and the issue closes itself. Do this after any change to `ops/results.py`, `incident.py` or the build workflow.

## Job time limits

Every job has a `timeout-minutes`: the daily stats ingest 120 (15 to 30 minutes at the spec's pace, twice), ESPN and the reports 45, the dbt build 120 (25 to 55 minutes), the backfills 330 (one season per job). A job that reaches its limit is cancelled; its Report step still runs and opens the incident naming the step that hung, and the Build workflow's concurrency group is released for the next day. The stalled-job notes under "Backfill status" say how to read a stats job that stopped making progress.

## Publish SLA and the watchdog

While a league is playing, the site is expected to serve a build no older than **30 hours**: builds run after the morning and the evening ingest, so one missed build still fits. Out of season the limit is 72 hours. The "Publish watchdog" workflow checks this every six hours from a GitHub-hosted runner, outside the pipeline: it reads the site's `/data/latest.json` and the build's `health.json` (whose feeds say which leagues are in season) and judges the build's age. In season it also reads the build's core feeds: a new build whose stats stopped landing (the evening light build goes live whatever the morning's stats did) is stale when a core feed's last landing, counted from now, is past that feed's allowance. A rollback pin is reported as pinned, not stale, until `fs-export unpin`; an unreadable health file means the season is unknown and the 30-hour limit applies. A stale build opens the "Publish stale" incident issue; the next fresh check closes it. The watchdog also starts the SQL warehouse and waits for it, as the build does (`ops.warehouse start`, #782). When the build is stale and the warehouse then answers, it dispatches Build lakehouse itself, unless a run is already queued or running, so a build lost to a warehouse that would not start is replaced within six hours instead of at the next ingest. Run it by hand from the Actions tab, or locally:

```bash
uv run python -m ops.watchdog --site https://fantasyscout.beronilla.rodeo
```

Every build's row in `ops.build_log` carries `schedule_delay_seconds`: how long after its cron the scheduled ingest that triggered it actually started (null for a dispatched run), and the run's step summary says the same in minutes. In the first week of November 2026 the morning cron fired three to seven hours late and the evening one about three, which puts the evening injury reports after tip-off, and on 2026-11-02 the morning ingest and the midday watchdog did not run at all. So the home runner host starts both runs itself, at 04:30 and 17:15 Eastern, and the GitHub crons stay as the fallback (`infra/host/README.md`: the script, the two scheduled tasks, their log, and the Linux cron equivalent). The landing is idempotent per day, so the cron's own run later lands nothing new. A day with no build: check the host's dispatch log first, then the Actions tab for a `workflow_dispatch` Ingest run around those times.

A stale incident means no Build lakehouse run promoted a build in time, which the pipeline's own incidents may not say: a home runner that is offline leaves the stats job queued (nothing runs, nothing reports), a schedule GitHub stopped firing produces no run at all, and a cancelled build never reaches its report step. Check, in order: the latest Ingest and Build runs and their conclusions; the home runners (`infra/runner`, "runner shows offline"); whether the schedules fired at all (GitHub disables them after 60 days without a push, and runs them late on busy hours). Then run Ingest and Build by hand.

## Home runner offline

The stats jobs run only on the home runners, so when both are offline the daily ingest's stats jobs queue (for up to a day, until GitHub cancels them), `workflow_run` never fires the build, and the site ages toward the 30 h limit while nothing reports until the watchdog does. `infra/runner/check.sh` on the host opens the "Home runner offline" incident every half hour, but a host that is itself down (power, ISP) opens nothing; the watchdog's "Publish stale" is then the first sign. To keep the site fresh without the runner:

1. **Run what does not need the runner.** Actions → Ingest → Run workflow with `source: espn`; when it finishes, again with `source: reports`. Each completed ingest triggers a build (the reports one a light build), so the ESPN box scores, lineups, injuries and the official reports stay current; only the league stats API's tables (play-by-play, shot charts, usage and tracking logs) wait.
2. **If a stats job is already queued**, cancel that Ingest run from the Actions tab; otherwise it holds the `stats-<league>` concurrency group and is cancelled by GitHub after a day anyway, which opens "Ingest cancelled: no build ran". Step 1's builds close that incident.
3. **Bring the runner back** with "Runner shows offline" in `infra/runner/README.md` (container stopped, unhealthy, or registration lost).
4. **Land the missed days.** Ingest with `source: stats` and `since` set to the first missed game date (`until` defaults to today). The landing is idempotent per game, so a window that overlaps what landed costs only the skipped requests. The build that follows fills the stats tables; the reconciliation summary in its report shows the seasons back at their usual match rates.

## Backfill status

`select source, league, season, count(*) runs, sum(landed) landed, sum(failures) failures from fantasyscout.ops.ingest_log group by 1,2,3 order by 1,2,3` shows what has landed. `assert_completeness` lists every final scheduled game still missing a box score or play-by-play. While a Backfill run is queued or running, the build leaves the league-seasons its title names out of that check, so the daily builds keep publishing; the dbt build step's log names each one in a notice (`ops.backfilling`, #420). The first build after the backfill finishes judges those seasons again, and a game still missing then blocks the publish. A backfill run's title must keep the form `Backfill <league> <seasons JSON> (<source>)` (the workflow's `run-name`); only `both` and `stats` count, since the others land no box scores.

While a job runs, its log (the `Land` step, or `land.log` in the runner's work directory) carries a `progress` line every 25 requests with the running rate; a healthy stats job shows 20 to 30 requests a minute. A job whose log has not gained a line in five minutes is stalled: the pacing never pauses longer than the 30 s cooldown after a rate limit, and a host that stops answering trips the circuit breaker within about a minute and fails the job. Should a job sit silent anyway, dump the process's Python stack from the runner host (`py-spy dump --pid <pid>` in a throwaway container sharing the runner's pid namespace) and compare with a fresh request from the same container; ADR 0004 records the one stall seen so far and what fixed it.

## Roll back a data build

Run the "Export data" workflow with `rollback`. Leave the build id blank to go back one build,
or give one from `list`. The site serves it within a minute, because the Worker caches
`latest.json` for 60 s.

Before the pointer moves, `fs-export` checks the target still has its manifest and key list and
refuses when either is gone (a prune cancelled midway deletes files before it rewrites
`builds.json`); `list` marks such an entry `incomplete`, so pick another. After the run, open
`/data/latest.json` and the Board: the build id and the data-as-of dates are the target's.

A rollback **pins** the site. `latest.json` and that build's entry in `builds.json` say so, and
`list` shows it. While the pin holds, nightly builds still run, publish their files and are
recorded in `builds.json`, but they do not go live. Pruning never removes the pinned build.

When the problem is fixed, run the workflow with `unpin`. Leave the build id blank to go live
with the newest build, or name one.

Locally, the same commands are:

```
uv run fs-export rollback --store r2 [--to <id>]
uv run fs-export unpin --store r2 [--to <id>]
```

## Fill a hole in the board ledger

`gold.fct_board_history` is the daily ledger of the board (one row per Eastern date, league and player) and the only history of the newer signals: every build merges the day's rows and a full refresh never rebuilds it. A nightly build that fails, or does not run, leaves a day without rows, and nothing else would say so. The warn check `warn_board_history_gaps` lists each missing day of the last 45 while the league was playing (it is in `ops.test_results` and on the Data Health page after every build). To put a day back:

1. Find a build that ran on the missing day. `uv run fs-export list --store r2` shows the kept builds with when they were created (seven are kept, so a hole older than a week has no source; the day is history and the warning stops after 45 days).
2. Download that build's ledger. The Parquet tables are private to the owner: signed in, open `/data/builds/<build id>/fct_board_history.parquet`; or fetch it the way the notebooks do, with the CI reader key (`notebooks/fs.py`, `FS_READER_KEY`, the `CI_READER_KEY` secret).
3. Put the file in the raw volume, under a folder of its own so no bronze model reads it (the Databricks CLI, signed in as the owner):
   ```bash
   databricks fs cp fct_board_history.parquet dbfs:/Volumes/fantasyscout/raw/recover/fct_board_history.parquet
   ```
4. Insert the day's rows, naming the columns so the order cannot be wrong, and only the day's rows (the file holds every day the ledger had when the build ran). Take the column list from `describe fantasyscout.gold.fct_board_history`; a kept build older than a change to the ledger lacks the columns added since, so leave those out of both lists and they stay null for the day:
   ```sql
   insert into fantasyscout.gold.fct_board_history (<the columns describe lists>)
   select <the same columns>
   from parquet.`/Volumes/fantasyscout/raw/recover/fct_board_history.parquet` as k
   where k.snapshot_date = date '2026-11-01'
     and not exists (select 1 from fantasyscout.gold.fct_board_history as h where h.board_history_sk = k.board_history_sk);
   ```
5. Remove the file from `recover/`, and run the next build (or `dbt test --select warn_board_history_gaps`): the day no longer appears.

## Cut a release

Versions are tags on `main`. Every PR carries a `release:*` label (the PR template asks for it) and `.github/release.yml` turns the labels into the release notes: breaking changes, features, fixes; `release:skip` and Dependabot's PRs stay out.

Run the "Release" workflow (Actions → Release → Run workflow) with the version, `MAJOR.MINOR.PATCH` without the `v`. It tags `main`, publishes the GitHub release with the generated notes and the data build the site was serving at that moment (its id and data-as-of dates), and opens a PR that bumps `pyproject.toml` unless it already reads that version; merge that PR when there is one. A version already tagged, or one that is not three numbers, fails the run before anything is written. The workflow and the label-driven notes came in #345; the skipped bump in #357. ADR 0014 records the convention.

The tags so far mark the phases: `v0.1.0` phase 0 (skeleton live), `v0.2.0` phase 1 (ingest), `v0.3.0` phase 2 (lakehouse), `v0.4.0` phase 3 (gold and quality), `v0.5.0` phase 4 (reconciliation), `v0.6.0` phase 5 (serving and the app), `v0.7.0` phase 6 (analysis surfaces), `v0.8.0` the platform-hardening milestone.

## Yahoo fixtures from the owner's pages

The League page offers a second Yahoo bookmark that saves the pages the import read as one file on the device (#1030), from the Yahoo page itself. Nothing is uploaded. To build fixtures from it:

1. Put the file in the repository's `private/` folder, which git ignores.
2. In `web/`, run `node scripts/yahoo-fixtures.mjs ../private/<file>.json tests/fixtures/data/yahoo-real ../private/yahoo-scrub.txt`. The last file is optional, kept in `private/`, and lists any other name to replace, one a line.
3. The script replaces each team's name (Team A…), each manager's name (Manager 1…) and the league id (12345). It writes nothing if any original string would be left, and it prints only how many were left, never the strings.
4. It can only scrub the names it knows: team names come from links to team pages, manager names from links to Yahoo profiles or elements whose class names a manager. Before committing, read the fixtures for any other name the pages hold, add it to the list and run the script again.

The file, the list and the owner's league id are never committed.

## Remove a source on request

ADR 0008 commits the site to complying when a source objects to its use here, and the `/sources/` page tells an operator to open an issue. When one arrives:

1. **Acknowledge in the issue** the same day: what the site takes from the source (the `/sources/` entry), and that collection stops now and the data follows.
2. **Stop the ingest.** Remove the source's job from the ingest workflow (`ingest.yml`: the matrix entry or the `fs-ingest land <source>` step) and from the planners (`ingest/<source>.py` keeps its code until the next step) in a PR labelled `release:breaking`. For a feed inside a source (one ESPN endpoint), remove that endpoint from the planner only. For one outlet's RSS feed, remove its entry from `ingest/rss_feeds.toml`; its landed files are `landing/rss/items/<league>/<season>/<date>/<feed_id>.<date>T<hour>.json` (with their `.meta.json`), and its claims are the `ai/claims` files whose source is `rss:<feed_id>`. Delete both, then `fs-ingest reindex --source rss --endpoint items` for each league and season. For one YouTube channel, remove its entry from `ingest/youtube_channels.toml`; its landed files are `landing/youtube/videos/<league>/<season>/<date>/<channel>.json` and `landing/youtube/transcripts/<league>/<season>/<date>/<channel>.<video_id>.json` (with their `.meta.json`), and its claims are the `ai/claims` files whose source is `youtube:<channel>`. Delete all three, then `fs-ingest reindex --source youtube --endpoint videos` and `--endpoint transcripts` for each league and season. If YouTube itself objects, every channel goes the same way and the `youtube` job leaves `claims.yml`.
3. **Remove what was landed.** On the lakehouse, delete the source's folder in the landing volume and its bronze tables; the silver and gold models that read them go in the same PR (dbt will not build a model whose source is gone), with their columns taken out of the marts, the export's column lists and the site's types, and the fixture refreshed:
   ```sql
   -- after the PR that drops the models has merged and built
   drop table if exists fantasyscout.bronze.<source>_<endpoint>;
   ```
   ```bash
   databricks fs rm -r dbfs:/Volumes/fantasyscout/raw/landing/<source>
   ```
   The player notes may quote a headline: the dated copies of their runs under `private/notes/players/history/` in the R2 bucket are not rebuilt, so delete those written since the source was first used (`npx wrangler r2 object delete`), or the whole folder when in doubt; the calls judged from them (#951) then start again from that day.
4. **Republish without it.** The next full build publishes a build without the source's data; the kept builds still hold it for up to seven days, so `uv run fs-export prune --store r2 --keep 1` removes those copies at once (it never deletes the live build or a pinned one); roll back is then not possible past that build, which the issue should say.
5. **Record it.** An ADR 0008 addendum naming the source, the date of the request and what was removed; the `/sources/` entry goes, and the footer's credit with it.

A request about a person's rows (a public athlete, coach or official) follows the same path for the rows that name them, with the ADR addendum describing the filter applied in silver.

