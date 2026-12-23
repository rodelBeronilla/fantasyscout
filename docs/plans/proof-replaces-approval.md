# Plan: proof replaces the owner's approval for changes here

Status: proposed by the factory and accepted on the owner's behalf on 2026-12-05 (host session, factory#367 stage 1). This file is slice 0. It changes nothing else; slices 1 to 8 become their own issues, in the order of item 6.

The rule the owner set on 2026-12-02 and confirmed on 2026-12-04: changes to this product merge and deploy without the owner, and proof, scaled to the risk, replaces the approval. His approval stays for three things only:

1. an action that cannot be undone and has no tested backup;
2. a change that widens what merges without him;
3. retiring the product.

Every claim below about what exists carries a file and line, read on `main` at `f3e61ae` (2026-12-05). Where a row says "missing", there is nothing to cite.

## 1. What stays guarded

Guarded means the pull request waits for the owner's Approve on its latest commit. Today the list is `risk_paths` in `.sdlc/factory.yml:49-63`.

| Path | Why it stays |
| --- | --- |
| `.sdlc/**` | The manifest, the state and the pillars are the gate's own rules; a change here decides what merges without him (rule 2). |
| `AGENTS.md` | The instructions every agent follows, including the do-not list. Same reason. |
| `.github/**` (all of it) | The checks, the deploys, the data workflows and `CODEOWNERS`. Today only `.github/workflows/**`, `.github/actions/**` and `.github/CODEOWNERS` are listed (`.sdlc/factory.yml:57-59`), so a new file elsewhere under `.github/` (a script, a template, a dependency-update config) would merge unguarded. The plan widens it. |
| `tools/dev/merge-pr.sh` | It is the merge step (`.sdlc/factory.yml:63`). |
| `infra/runner/**`, `infra/host/**` | They take effect only by hand on the home machine (`.sdlc/state.md`, "Live-only settings", line 153), so no deploy can roll them back. Rule 1. |
| `ingest/store.py` (new) | The landing backends. The Databricks write sends `PUT` with `overwrite=true` (`ingest/store.py:379-384`), and the landing has no backup (`.sdlc/factory.yml:40-41`, #1149). A change here can destroy data that cannot be fetched again. Rule 1. Not listed today. |
| The resettle option (new): `ingest/land.py`, `ingest/cli.py` | `resettle_days` fetches settled games again and overwrites them (`ingest/land.py:128,393-397`, `ingest/cli.py:125,175`; wired to `--resettle-days` at `.github/workflows/ingest.yml:48,163-179,266-278`). Rule 1. Not listed today. |
| `worker/wrangler.toml`, `worker/src/policy.ts` | Routes, the custom domain, bindings, the CSP and security headers (`.sdlc/factory.yml:61-62`). They stay until the worker proof of slice 7 reads them back on a preview. |

What leaves the list, and when. Each exit is its own Guarded pull request, so the owner approves every widening (rule 2):

- `web/**`: after slices 1 to 3 give it a preview check, a watch window with rollback, and the proof script. Slice 4.
- `methodology/**`, `export/**`, `dbt/**`: after the numbers proof of item 3 exists. Slice 5. Until then a change here may alter a published number and nothing in the repository compares before and after.
- `infra/**` except `infra/runner/**` and `infra/host/**`: after the dry run of item 3. Slice 6.
- `worker/**`, with its two files last: slice 7.

Also kept off-limits, though not a path: deleting R2 objects or landing data, `fs-export prune`, `delete-orphans` and `resettle_days` sweeps stay on the owner's do-not list (`AGENTS.md`, "Do not, without the owner's word"). Item 5 makes that hold by construction.

## 2. The proof every change needs

| Proof | Today | Where |
| --- | --- | --- |
| Local checks green | **Exists.** `fs-dev check` runs ruff, mypy, the dbt sample on DuckDB, pytest and the web and worker steps; the manifest runs it as a local check. | `ops/dev.py:47-74`, `.sdlc/factory.yml:25-32` (the `fs-dev check` line is 27) |
| The five CI checks, branch up to date | **Exists.** Required by branch protection. | `.sdlc/factory.yml:19-24`; jobs in `.github/workflows/ci.yml:20-155` |
| An independent review run that approves | **Exists in the factory, but its verdict is not a required status.** The review agent writes approve or block on the pull request; the required list holds only the five CI checks. | `.sdlc/factory.yml:19-24`; `AGENTS.md`, "Merging" |
| A check of the preview deploy | **Missing for factory pull requests.** The preview Worker is deployed only from `preprod` (`.github/workflows/deploy-web.yml:3,18`; `.sdlc/factory.yml:10`), the factory never pushes `preprod`, and `AGENTS.md` says nothing resets it after a factory merge. The smoke test exists (`deploy-web.yml:218-262`) but never runs against a pull request. | slice 2 |
| A watch window after the production deploy, with rollback | **Missing.** `live.window` is `null` (`.sdlc/factory.yml:16`). The smoke test runs once, right after the deploy, and no workflow runs `wrangler rollback`; the command exists only as text in the manifest (`.sdlc/factory.yml:13`) and the runbook (`docs/runbooks/deploy-rollback.md`). | slice 1 |

No step above relies on a person looking at the result: each ends in a pass, a fail or a rollback that a script decides.

Proof for every change, once slices 1 to 3 are in: local checks, CI checks, review agent approve, preview smoke test, production smoke test, watch window.

## 3. Extra proof by kind of change

One script, `ops/proof.py`, run as a step of `fs-dev check` (so the manifest's local checks at `.sdlc/factory.yml:27` run it, and so does CI). It reads `git diff --name-only "$(cat /work/base-sha)"` when that file exists, and otherwise the diff against `origin/main`, and picks its checks from the changed paths. A path it does not know adds no check and is reported, never silently passed. Its tests live in `tests/` and use invented data written by hand.

| Changed paths | Proof | Runs in the factory's container (no credential) | Cannot be proven there |
| --- | --- | --- | --- |
| `methodology/**`, `export/**`, `dbt/**` | Build the dbt sample (`dbt/sample/build_sample.py`, `ops/dev.py:50-56`) and the export at the base commit and at the head, in two scratch directories; compare every output table and file; fail on any difference the pull request body does not list in a block headed `Expected differences`, one line per table and column. An empty block means "no difference". | Yes: the sample is committed fixtures, DuckDB runs locally, no credential is needed. | The effect on the full lakehouse and on the owner's league, which is not "real data" inside the container. That is left to the publish gate in `.github/workflows/build.yml` and the data rollback (`.sdlc/factory.yml:15`), and to the cross-path tolerance already decided (`.sdlc/state.md`, #995: up to 1e-4 if the ranking is identical, no missing rows). The pull request body must say so. Real league data never enters a brief or a test (`AGENTS.md`). |
| `infra/**` outside `runner/` and `host/` (the Databricks bundle) | A dry run: `bash -n` on shell files, `shellcheck` where installed, a YAML parse of the bundle files, and a scan that no file holds a literal secret. | Yes. | `databricks bundle validate` and a deploy need a workspace credential, absent in the container. A bundle change is proven for syntax only; the script prints that. |
| `worker/wrangler.toml`, `worker/src/policy.ts` | (a) A unit test that asserts the headers `policy.ts` returns and the routes in `wrangler.toml`, plus the wrangler dry run (`ops/dev.py:73`). (b) On a pull request in CI, the response headers and routes read back from the preview Worker URL by the smoke test (slice 2). | (a) yes. | (b) needs the Cloudflare token, so it runs in CI, not in the container. In the container only (a) is proof. |
| Landing code (`ingest/**`, `infra/**`, `.github/**`) | The no-delete rules of item 5. | Yes. | |

## 4. The watch window

A job in `.github/workflows/deploy-web.yml`, after the production smoke test (`:218-262`), that runs when the deploy touched the app.

- **Reads:** `https://fantasyscout.beronilla.rodeo/` and `https://fantasyscout.beronilla.rodeo/data/latest.json` (`.sdlc/factory.yml:7-9`): `build_id` and `data_as_of` per league. Before the deploy starts, the job saves both values.
- **For how long:** 15 minutes, one read a minute. The number is a setting in the workflow and is written into `live.window` of the manifest (`.sdlc/factory.yml:16`).
- **A regression is any of:**
  1. `/` or `/data/latest.json` is not 200 in two reads in a row (one failed read is retried once, so a network blip does not roll back);
  2. `/` lacks `FantasyScout` or the Content-Security-Policy header (the checks already at `deploy-web.yml:236-240`);
  3. `latest.json` has no `build_id`;
  4. `data_as_of` for a league is older than before the deploy, unless `build_id` changed during the window (a data publish moved it; that belongs to the data workflow's gate and its own rollback, `.sdlc/factory.yml:14-15`, not to this deploy).
- **On a regression:** the job runs `npx wrangler rollback --env production` from `worker/` (the command at `.sdlc/factory.yml:13`), reads the two URLs once more, opens an issue labelled `data-incident` titled "Deploy regression: <sha>" with the failing read (that label and title family are what the morning check reads, `.sdlc/state.md`), and fails the run. Nothing waits for a person. If the read after the rollback also fails, the issue says the previous version is bad too.
- **Resources:** one `curl` loop with a hard time limit. It guards against ballooning (a cap on the loop's run time) and never throttles normal work (the owner's rule of 2026-12-05).
- **Concurrency:** the deploy group does not cancel (`deploy-web.yml:25-27`), so the next deploy waits for the window: at most 15 minutes of delay, accepted.
- **What a Worker rollback cannot do:** undo a data publish. Data keeps its own path (`.sdlc/factory.yml:15`).

## 5. What cannot be undone, and how the plan keeps it so by construction

The raw landing has no backup (`.sdlc/factory.yml:40-41`, #1149), and observed-only feeds cannot be fetched again (`.sdlc/factory.yml:38`). Until a backup has been restored in a test, nothing in this repository deletes or overwrites landing data without the owner. Not by promise: four checks fail a pull request that tries.

1. **A test** in `tests/` asserts that the landing `Backend` protocol (`ingest/store.py:140-146`: `read_bytes`, `list_files`, `write_bytes`, `ensure_directory`) and every class implementing it have no method named like `delete`, `remove`, `unlink`, `rmtree` or `truncate`. Today the protocol has none; the test keeps it so.
2. **A rule in `ops/proof.py`** that fails any diff adding, in `ingest/**`, `infra/**` or `.github/**`: an HTTP `DELETE` verb, `rm`, `rmtree`, `unlink`, a new overwrite of a landing path, or the words `prune`, `delete-orphans`, `--delete` or `--resettle-days` added to a workflow that did not have them. Only added lines are read, so existing lines are not flagged.
3. **Guarded paths:** `ingest/store.py`, the resettle code and all of `.github/**` stay guarded (item 1), so a pull request that relaxes 1 or 2 by editing workflows or the store waits for the owner.
4. **The rule protects itself:** slice 4 adds `ops/proof.py` and its test file to the guarded list, so weakening the rule needs the owner.

Allowed without the owner, and why: pruning old R2 builds (`export/build.py:318`; the command at `export/cli.py:118,187-189`; seven kept, `export/layout.py:15`) and deleting an orphan build (`export/build.py:400`), because a published build can be rebuilt from the landing (`.sdlc/factory.yml:42`, `rebuildable_from: landing`). The commands stay on the owner's do-not list for agents, and rule 2 above fails a diff that adds them to a workflow.

The owner's decision on a landing backup (#1149) is the one thing that would change this item; see item 7.

## 6. The order of the work

Each slice is its own issue and can merge on its own. "Guarded" means it waits for the owner. Every slice's bar is on its issue before the work starts, and every slice passes the local checks and a review agent.

0. **This plan**, `docs/plans/proof-replaces-approval.md`. Risk: Low (outside `.sdlc/`). Bar: the file has items 1 to 8; the word-list grep finds nothing the change added; the pull request adds nothing else.
1. **Post-deploy watch window** in `.github/workflows/deploy-web.yml`, as item 4, and `live.window` set in `.sdlc/factory.yml`. Risk: Guarded (`.github`, `.sdlc`). Bar: a test of the polling logic against a local fake server shows each regression in item 4 triggers the rollback step and each non-regression does not; the workflow YAML validates (`ci.yml:33`); the job fails closed. This is the first slice toward one ordinary `web/**` change going from an issue to live with no approval; slices 2 to 4 finish it.
2. **Preview check for each factory pull request.** CI on a same-repository pull request uploads a Worker version to the preview Worker under a preview alias named by the pull request number and runs the smoke test (`deploy-web.yml:218-262`, extracted so both use it) against that URL, including the header and route read-back. A fork's pull request never gets the token. This replaces relying on `preprod`. Risk: Guarded (`.github`). Bar: the smoke test fails on a missing CSP.
3. **`ops/proof.py` and tests**, run from `fs-dev check`: path selection, the landing no-delete rules and the Backend protocol test (item 5). Risk: Low (`ops/` and `tests/` are unguarded), though the rule protects data. Bar: tests show each rule fails a diff that breaks it and passes one that does not; an unclassified path is reported.
4. **Narrow the list.** Remove `web/**` from `risk_paths`; add `ingest/store.py`, the resettle files, `ops/proof.py` and its tests; widen `.github/workflows/**`, `.github/actions/**` and `.github/CODEOWNERS` to `.github/**`; correct `CODEOWNERS` (`.github/CODEOWNERS:1-2` still says the owner reviews every change) and the protection notes (`.sdlc/factory.yml:19`, `.sdlc/state.md:165`) to what is enforced since 2026-12-05. Risk: Guarded, the owner approves (rule 2). Needs slices 1 to 3 merged. The owner then flips `owner_approves_all` (item 7). After this, one ordinary `web/**` change goes live with no approval.
5. **Numbers proof** in `ops/proof.py`, as item 3, with the `Expected differences` block. Then, in a second pull request, remove `methodology/**`, `export/**` and `dbt/**` from `risk_paths`. Risk: the proof is Low; the list change is Guarded. Bar: a change that alters one sample number without a listed line fails; one that lists it passes.
6. **Dry run for the Databricks bundle** (item 3), then remove the rest of `infra/**` from `risk_paths`, keeping `infra/runner/**` and `infra/host/**`. Risk: Low, then Guarded.
7. **Worker proof:** the headers unit test and the dry run on the two files, wired to the preview read-back of slice 2; then remove `worker/**` from `risk_paths` only after the read-back has caught a deliberately broken header in a test pull request. Risk: Low, then Guarded.
8. **The review agent's verdict as a required check.** A repository setting, so the owner's (item 7); the slice records his answer and updates `checks.required` in the manifest. Risk: Guarded.

## 7. What only the owner can do

- Turn off `owner_approves_all` for this repository on the factory host, after slice 4 merges. It is a host setting, not in this repository.
- Approve each Guarded pull request in item 6 (slices 1, 2 and 4, and the list changes of 5, 6 and 7), including every change to `.github/**` and `.sdlc/**`.
- Decide whether the review agent's verdict becomes a required status check (a repository setting; slice 8).
- Decide the landing backup (#1149). Until a backup exists and a restore has been tested (`.sdlc/factory.yml:40-41` are `null`), item 5 stands.
- Already done on 2026-12-05 01:56 UTC, taken as given: branch protection on `main` asks for 0 approvals and no code-owner review; the five required checks, the up-to-date rule, a required pull request, linear history, no force push and no branch deletion are unchanged. To undo: put back `required_approving_review_count: 1` and `require_code_owner_reviews: true` from the file saved on the host (`factory-host\fantasyscout-protection-before-2026-12-04.json`).

## 8. What this plan does not let merge without the owner

No step lets a change to `.sdlc/**`, `AGENTS.md`, `.github/**`, `tools/dev/merge-pr.sh`, `infra/runner/**`, `infra/host/**`, `ingest/store.py` or the resettle code merge without him; slice 4 adds the last two and the proof script, and none removes any of them. Every removal from the list is its own Guarded pull request that he approves. Nothing here deletes data, and nothing here retires the product.
