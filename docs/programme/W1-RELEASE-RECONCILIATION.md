# Wave 1 — P4.7 release reconciliation record

Programme: KLI Capability Enhancement Programme, frozen v2.4
(`docs/KLI-PROGRAMME.md`, digest in `docs/KLI-PROGRAMME.sha256`).
Recorded 17 December 2026. Engineering record only: every action marked
**owner** below still needs the programme owner's authority.

## 1. PR dispositions

| PR | Disposition | Evidence |
|---|---|---|
| #7 `feature/native-mailbox-evidence` | **Retire whole PR** (owner closes) | File-level review below. Merge base `dc3e135`; 14 files. |
| #8 | **Retire** (owner closes) | Head is an ancestor of main: nothing left to merge. |
| #9 `claude/relaxed-sagan-hng6wn` | **Integrated** | Head `bef6f42` is in main by merge commit `e1f01ac`. |
| Komova #632 | **Resolved by owner** | Another repository. The owner reported its issues resolved on 17 December 2026. |

### PR #7 file-level review

| File group | Decision | Reason |
|---|---|---|
| `controlled_smtp.py` and its test | Retire | SMTP probing is prohibited by the frozen plan and the README. |
| `native_mailbox.py`, `native_mailbox_api.py`, mailbox docs | Retire | A directory-receipt source. It belongs to P1.3, which is deferred. |
| `native_email_check.py`, the `api.py` attach, the static UI | Retire | An owner diagnostic outside the plan's scope. |
| `test_adversarial_remediation` exact-tool-set assertion | Already preserved | Main already asserts the exact eight-tool set. Nothing to reapply. |

No safeguard from #7 needs reapplying. No verification capability was added.

## 2. Production and main

Railway project "KomodoWorks Lead Intelligence". The environment named
`staging` serves the live domain and is treated as production.

| Service | Live deployment | Revision |
|---|---|---|
| `lead-api` | `870a5e77-2322-4a37-83b7-ad7aae6fbfcd` | `0fb3141` |
| `lead-contact-worker` | `ddaa0823-96d7-406e-bd8b-55b694d74a46` | `0fb3141` |
| `lead-bootstrap` | `5f731973-c9db-481f-b08a-7b7642944b3c` | `0fb3141` |

- The API and the worker run the same revision, so they are compatible.
- Main (`e1f01ac`) is one merge ahead of production. It adds `bef6f42`
  (PR #9): 9 files, 439 insertions and 39 deletions. It adds no migration.
- One API deployment of `c08d9c8` (`1b7df85a-…`) failed at the
  pre-deploy command. It was superseded by `0fb3141`; nothing of it is live.
- The `lead-bootstrap` config pins source commit `d161aec`. Its start command
  asserts that the database revision is one of 0011, 0012 or 0013, upgrades
  to `0013_title_research`, then applies `deploy/roles.sql`.

### Wave 1 changes not yet in production

These are on branch `claude/relaxed-sagan-hng6wn`, in PR #10:

| Commit | Criterion | Migration |
|---|---|---|
| `6a946a2` | P1.4: scheduled CRO refresh lock and failure alert | none |
| `3acbc72` | P4.4: interrupted-search attempt ledger | `0014_title_attempts` plus `roles.sql` grants and RLS |
| `a881645` | P4.1/P4.2: `kw-identity-compare` | none |

To deploy them, the owner must:

1. Merge PR #10 into main.
2. Change the bootstrap start command:
   - accept 0011, 0012, 0013 or 0014 as the current revision;
   - upgrade to `0014_title_attempts` (`deployment.REVISION`);
   - re-apply `deploy/roles.sql`.
   This must run before the API and the worker start on the new revision:
   `check_runtime` requires the database to be at exactly `0014_title_attempts`.
3. Deploy the API and the worker together on the same revision.

## 3. Rollback procedure

Rollback points (Railway shows `canRollback: true` for each):

| Service | Roll back to | Revision |
|---|---|---|
| `lead-api` | `870a5e77-2322-4a37-83b7-ad7aae6fbfcd` | `0fb3141` |
| `lead-contact-worker` | `ddaa0823-96d7-406e-bd8b-55b694d74a46` | `0fb3141` |
| `lead-bootstrap` | `5f731973-c9db-481f-b08a-7b7642944b3c` | `0fb3141` |
| Earlier `lead-api` | `27907476-a895-44d5-a00b-8947e5efd95d` | `a327e7a` |
| Earlier `lead-contact-worker` | `718797d1-554a-49c1-88d4-fa568afe363e` | `1759f55` |
| Earlier `lead-bootstrap` | `ce0b4ae4-4c50-48f2-a9f4-7d306b5e7b43` | `1759f55` |

1. Stop the worker so that no title research run is in flight.
2. If the database is at `0014_title_attempts`, downgrade the schema to
   `0013_title_research`. This drops only `title_research_attempts`, which
   holds per-batch recovery state and no evidence or contacts. It is required:
   `check_runtime` refuses to start when the database revision differs from
   the code's `REVISION` ("Database migration required").
3. Roll the API and the worker back together, to the same revision.
4. Readiness check: `GET /health` returns `alive`, and `GET /ready` returns
   `ready`. With production auth enabled, `/ready` runs `check_runtime`, which
   confirms the role, the revision and RLS.
5. Workbook check: an owner workbook export still opens and pending contacts
   are still kept apart.

## 4. Scheduled CRO refresh (P1.4)

Live since 17 December 2026 as Railway service `lead-cro-refresh`
(`a64b60b8-382a-4c02-8bb7-26bde8622ed7`). It is a cron service: it runs
once and exits, and never runs inside the API or the worker.

| Setting | Value |
|---|---|
| Source | `main`, pinned to `e899fc6`, `deploy/Dockerfile` |
| Schedule | `0 3 * * *` (03:00 UTC), restart policy `NEVER` |
| Database | `KW_DATABASE_URL` references the bootstrap's `KW_MIGRATION_DATABASE_URL` (owner role, runbook section 3a) |
| Approvals | References the bootstrap's `KW_CRO_COMPANIES_APPROVAL` and `KW_FIRST_PARTY_APPROVAL` |
| Snapshots | A private temporary directory per run, removed on exit. The usable data is the database import. A failed download never replaces it. |

Command:
`sh -c 'umask 077; d=$(mktemp -d); kw-cro-bootstrap --from-env --dataset companies --live --refresh --private-root "$d"; s=$?; rm -rf "$d"; exit $s'`

How the command behaves:

- It holds a single-run lock: a PostgreSQL advisory lock.
- It skips if an import ran in the last 20 hours.
- On failure it exits with status 1 and emits `{"refresh":"failed","alert":true}`.
  The previous import is kept.

Evidence:

| Acceptance | Evidence |
|---|---|
| Successful authorised refresh receipt | Manual run, 17 Dec 2026 15:30 UTC. Dataset `companies`, CC-BY-4.0. Snapshot SHA-256 `1d5d9575…666df4`, 47,801,426 bytes. 831,948 rows; 136,192 unique candidates; `refresh: completed`. |
| Successful subsequent scheduled invocation | First scheduled run, 18 Dec 2026. Started 03:03:45 UTC, logged `{"refresh":"skipped_recent_import"}` at 03:03:54 (the 15:30 import was within 20 hours), exited successfully (deployment `60314291` SUCCESS). |
| No duplicates on unchanged data | `tests/test_registry_refresh_p14.py` |
| Invalid input preserves previous snapshot | `tests/test_registry_refresh_p14.py` |
| Failed execution alerts | `tests/test_registry_refresh_p14.py`; alert line plus non-zero exit, visible as a failed cron run in Railway |

## 5. Wave 1 status

Production runs `e899fc6` on the API (`029ad23b`) and the worker (`a8b8093b`).
The database is at `0014_title_attempts`. The bootstrap command was updated
as described in section 2.

The PR #14 grant lets `kw_api` read `runs.finished_at` only, for `lead_status`.
The 17 December bootstrap redeploy on `dbd8a23` (`1c85cbc6`) did not apply it:
the bootstrap applies only the part of `deploy/roles.sql` after its
"No API or general worker access" marker, and the grant sits above it. The
grant was applied on 18 December at 06:03 UTC by the bootstrap redeploy on
`5a70641` (`b2670ea5`), whose start command grants it explicitly and checks
that `kw_api_login` can read `runs.finished_at` but not `runs.result_json`.
Its log reads "KLI migration 0014, contact grants and runs.finished_at grant
committed". The API logs show no `runs` permission errors after that time.

| Criterion | Status | Remaining |
|---|---|---|
| P4.7 Release reconciliation | Done | — |
| P1.4 Registry refresh | Done (receipt and scheduled run recorded) | — |
| P4.4 Interrupted-search recovery | Done (tests, deployed) | — |
| P4.1 Engineering evaluation | Tool built and tested | Identity v2 default decision, after P4.2 |
| P4.2 Unseen company evaluation | Tool ready | Owner: independent adjudicator, label file of ≥30 companies, live check |
| P4.8 Approval renewal | Not started | Owner: renewed approval recorded before 17 March 2027, 09:30 UTC |
| P1.5 End-to-end production test | Not started | Owner: authorised owner session, workbook check |

Wave 1 cannot close until P4.2, P4.8 and P1.5 pass and the identity v2
default decision is recorded. All of them need owner input.
