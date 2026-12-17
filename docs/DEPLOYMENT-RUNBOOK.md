# Owner-only Railway release runbook

## Hard stop
No deployment, merge, Railway change, paid provider activation or named-contact processing is authorized by this document. The owner must first accept the exact candidate's remediation register, independent evidence, complete CI and security reports. A successful synthetic pipeline alone is insufficient. While the handover is NOT READY or BLOCKED, stop before creating or modifying any hosted resources.

## 1. Local release identity (read-only)
From a clean checkout of the owner-approved candidate SHA:
```bash
set -euo pipefail
test -n "${APPROVED_SHA:?Set the exact approved candidate SHA}"
test "$(git rev-parse HEAD)" = "$APPROVED_SHA"
test -z "$(git status --porcelain)"
python -m pip install -c requirements/constraints-py311.txt -e '.[test,web,postgres]'
python -m compileall -q src migrations
python -m pytest -q -m 'not e2e and not perf and not postgres'
docker build -f deploy/Dockerfile -t kw-leads:owner .
docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m -v "$PWD/scripts/release_smoke.py:/tmp/release_smoke.py:ro" --entrypoint python kw-leads:owner /tmp/release_smoke.py
docker image inspect --format='{{.Id}}' kw-leads:owner
```
Check the actual approved CI run, candidate source hash, merge-tree equality, JUnit, image ID, image vulnerability report and CycloneDX SBOM. If rebuilding, scan that exact new image again; a mutable base tag does not guarantee bitwise reproduction. Do not waive findings without exact-component review. The dependency registry is initially empty: the risk-based gate remains blocking until every affected component has an evidenced disposition. Record owner decisions for accepted residual risks. Keep the final scan tied to the image actually deployed. Never use a mutable branch as the release identity.

## 2. Owner-approved isolated staging
Only after explicit approval, inspect existing Railway service names, environment and deployment history. Select one approved EU region for all services and storage, private PostgreSQL 17 with pgvector, persistent volume, encrypted off-service backups, WAL archiving, retention and restore plan. No public database TCP proxy. Preserve the existing Komova production service. Keep staging data synthetic until source permissions and lawful processing are separately authorized.

Use the existing staged service names and verify they match the fixed private wake hostname. Build the candidate using deploy/Dockerfile. Configure one API replica because Komova sessions are in memory. Configure one private contact worker; do not attach a public domain to it. Do not enable scheduled watches by default.

## 3. Database initialization (owner migration task, never API startup)
Run from the approved release image/source with the private migration DSN injected only into the task. All credentials must be distinct, randomly generated, at least 24 characters; do not print them or place them in CI.
```bash
set -euo pipefail
test -n "${KW_MIGRATION_DATABASE_URL:?}"
KW_DATABASE_URL="$KW_MIGRATION_DATABASE_URL" alembic upgrade head
KW_DATABASE_URL="$KW_MIGRATION_DATABASE_URL" alembic current
python deploy/provision_roles.py
```
Expected revision: 0013_title_research. Provision requires KW_API_DB_PASSWORD and KW_WORKER_DB_PASSWORD. For the contact stage, inject KW_CONTACT_READER_DB_PASSWORD, KW_CONTACT_WORKER_DB_PASSWORD, KW_CONTACT_REVIEWER_DB_PASSWORD and KW_CONTACT_VERIFIER_DB_PASSWORD as appropriate; missing optional credentials do not silently create logins. Existing runtime logins cause the bootstrap to fail rather than rotate secrets; apply a separately reviewed roles.sql/grant reconciliation and credential rotation procedure. Confirm restricted memberships, RLS, no table ownership/administrator privileges. Never put migration credentials in runtime services.

## 3a. Populate the company graph (separate finite owner task)

Migrations and role provisioning do **not** populate the registry. A healthy API and worker can therefore return a zero-scan completed selection. Check the owned request status: `selection_outcome=company_seed_required` means no unsuppressed company accounts are visible to the selection role. Do not retry the worker or manufacture another request.

Run the following using the **same approved release image** as the API/worker, only on the private owner maintenance task, not as the API or contact worker startup command. Use the existing reviewed `KW_CRO_COMPANIES_APPROVAL` manifest; independently confirm its current expiry, exact dataset, URL and licence. Never log the manifest, credentials or raw records.

```bash
set -euo pipefail
umask 077
test -n "${KW_MIGRATION_DATABASE_URL:?}"
test -n "${KW_CRO_COMPANIES_APPROVAL:?}"
private_root=$(mktemp -d)
trap 'rm -rf "$private_root"' EXIT
KW_DATABASE_URL="$KW_MIGRATION_DATABASE_URL" python -m lead_engine.live_cro --from-env --dataset companies --private-root "$private_root" --live
```

Check the actual receipt and positive `unique_candidates` count. Registry import is content-hash idempotent and only creates provisional candidates; turnover, headcount, role, email and delivery evidence still need independent validation. Run filings independently if the separate approval is valid (`--dataset filings_2024`); the filing index is not financial figures. Do not rerun role provisioning on an initialized database. If the bulk endpoint responds with a redirect, changed catalogue or other rejected response, stop: do not weaken the pinned-host and approval rules. An owner may instead import a separately acquired, licence-reviewed, hash-verified private CRO snapshot through the existing `kw-leads import-cro` command, recording the acquisition receipt separately.

Recover the exact existing request with `list_lead_requests`, inspect `lead_status`, and call `advance_leads` on the same ID when `selection_retry_available=true`. No new request or change of search parameters is needed. A completed scan with no eligible match must be reported separately from an unseeded graph. A nonzero provisional selection is not a qualified lead count.

After company selection, the approved-source worker may still be blocked. For publisher search, set an independently reviewed free-credit approval (`KW_PUBLISHER_SEARCH_APPROVAL`) and matching provider credential (`KW_BRAVE_SEARCH_API_KEY` or `KW_PARALLEL_API_KEY`) on the private contact worker only. Confirm provider hard cap, expiry, daily/monthly/request limits and terms. A publisher candidate is not source permission. Activate actual reviewed per-company sources through the existing `lead_engine.publisher_discovery` / `lead_engine.contact_queue` owner commands; never let a chat agent approve a source or automatically promote search results. Re-wake the same request after approval. Keep the API and worker pinned to the same approved commit. Verify real nonzero collection receipts and reviewed contacts; an empty XLSX or green health check is not acceptance.

## 3b. Scheduled owner tasks (W1: automation without search)

Both are finite, idempotent owner-role tasks on the same approved image. They are scheduled jobs (for example Railway cron), not services, and never run inside the API or the contact worker. The contact worker role still cannot issue source permissions or accept claims; that boundary is unchanged.

- **Daily CRO refresh (A1):** `kw-cro-bootstrap --from-env --dataset companies --live --refresh --private-root "$private_root"`. Skips if a register import finished in the last 20h; an unchanged snapshot replays. After a new snapshot, companies absent from it are no longer selected. `corpus.refresh_due` turns true if no import has finished for 36h. If `KW_FIRST_PARTY_APPROVAL` lists recognition lists, they are re-imported after the refresh.
- **Site resolution (A3/A4):** `kw-site-resolution --pending` (hourly is sufficient), or `--request <id>`. Requires the owner's `KW_FIRST_PARTY_APPROVAL` (O3): `approved_by`, `permission_ref`, `expires_at`, `max_companies` (≤100), `max_fetches` (≤800), optional approved `recognition_lists` of `{url, list_id, year}`. Candidate domains originate from approved recognition links, reviewed trading aliases and bounded legal-name guesses. A separately enabled five-company engineering pilot (`keyless_search: true` in `KW_FIRST_PARTY_APPROVAL`, `max_companies` ≤5) may additionally use the documented unauthenticated Parallel anonymous MCP search endpoint. This does not enable the persisted publisher-search provider stage (D3). It sends only a company-name query, performs at most five sequential searches per invocation, never sends an API key, stops on provider errors or quota refusal, and retains no raw search response, snippet or unverified search-result list. Search candidates need independently fetched first-party ownership proof; a matching registration on a directory listing alone cannot verify a domain. A verified website can still be an unqualified prospect, and its mailbox status is separate. The keyless provider is free and rate-limited per IP; this pilot is not authorization for unrestricted commercial deployment. See https://parallel.ai/mcp and https://parallel.ai/pricing. A homepage redirect can nominate an alternative domain, but the new domain is checked separately against its own robots policy and ownership evidence; a redirect never transfers trust. At most six candidate domains are checked. The owner task reads robots.txt and follows relevant public same-site legal/privacy/terms, contact/about and leadership links, with fixed fallback paths, at most ten URL visits per candidate and the shared fetch cap. Query URLs, cross-site links and robots-disallowed paths are not fetched. Ownership requires a conflict-free CRO registration or strong independent corroboration (brand/name plus current registered Eircode, or brand/name/activity plus two independently approved directory publishers); weak evidence remains review-only. Legal-only pages are not issued contact-research manifests. The result reports each attempted company's outcome and fetch count. Then re-wake research on the same request.
- **Mailbox verification (A7/D2):** verifier role only, `python -m lead_engine.independent --approval <file> --request <id> --live`. Unset by default (EUR 0). A zero budget cannot be approved; only allowlisted, reviewed, published addresses are sent.

## 4. API service configuration
Set Railway secrets/variables privately:
- KW_DATABASE_URL: restricted kw_api_login PostgreSQL DSN, private host.
- KW_REQUIRE_PRODUCTION_AUTH=1.
- KW_KOMOVA_AUTH_ENABLED=1. Default access mode `allowlist` requires explicit Komova admin subject IDs. For the owner-approved shared workspace, set `KW_KOMOVA_ACCESS_MODE=managed_roles` and `KW_KOMOVA_RESEARCH_ROLES=member,restricted` (omit either role to deny it). In managed mode existing Komova admins are administrators and configured roles are lead users. Optional `KW_KOMOVA_ALLOWED_SUBJECTS` narrows access for every role. No self-registration, role assertion, or password-hash sharing. Role is re-read upstream on each call.
- Do not set legacy OIDC or bearer development configuration simultaneously. Existing Komova authentication is delegated over fixed TLS upstream https://internal.komodoworks.com; no separate production Keycloak or shared password/JWT database is required. The dashboard origin is fixed at https://leads.komodoworks.com. Confirm MFA and owner accounts upstream, with no pending password-change flag.
- For the opt-in built-in Komova Chat connection, set KW_KOMOVA_CHAT_MCP_ENABLED=1 only after the companion Komova release is deployed with KOMOVA_LEAD_MCP_ENABLED=1. The fixed upstream /auth/lead-mcp/me verifies purpose-bound credentials (two-minute lifetime), role, and credential epoch on every call. No shared admin credentials or general login JWTs are accepted by this path. This flag can be turned off independently without disabling dashboard logins or existing short-lived MCP tokens.
- KW_MCP_ENABLED=1 only for approved authenticated client acceptance. Short-lived per-user MCP bearer is minted using POST /auth/mcp-token from a valid session; never disclose the upstream token. Only the authenticated user's request can be advanced, researched, cancelled or exported; curated company/contact evidence and global budgets are shared. Source and claim administration, suppression, watch scheduling, publisher review and unverified email hypotheses remain administrator-only. This is a shared internal workspace, not customer-tenant isolation.
- Leave KW_CONTACT_PROCESSING_APPROVED, KW_CONTACT_READ_DATABASE_URL and KW_RESEARCH_WAKE_SECRET unset until contact processing is approved and restricted reader/worker grants verified.
- Keep optional semantic model and taxonomy configuration disabled until pinned corpus/model artifacts are reviewed; set path and SHA together if enabled.

API command:
```bash
uvicorn lead_engine.api:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log
```
Use /ready for health gate. Do not expose publicly until private readiness and TLS/auth controls verified. HTTPS on the fixed dashboard hostname is required for secure cookies and origin checks. Confirm exact host and owner-controlled DNS before enabling login.

## 5. Private contact worker (separate owner authorization)
Only after lawful purpose, source policy, reviewer process and isolated credentials are approved:
- API: KW_CONTACT_PROCESSING_APPROVED=1, KW_CONTACT_READ_DATABASE_URL restricted kw_contact_reader_login DSN; KW_RESEARCH_WAKE_SECRET strong random secret of at least 32 characters.
- Worker: KW_DATABASE_URL restricted kw_contact_worker_login DSN; KW_CONTACT_PROCESSING_APPROVED=1; same KW_RESEARCH_WAKE_SECRET. Confirm service name lead-contact-worker and private endpoint http://lead-contact-worker.railway.internal:8000. No public hostname.
- Keep external search and verifier credentials/approval manifests unset until each provider's terms, contract/DPA, limits and costs are approved. No paid calls by default.
- Verify reviewer/verifier roles separately; worker must not be able to accept its own claims. Source manifests and controlled provider labels remain private.
```bash
uvicorn lead_engine.contact_worker_api:create_app --factory --host :: --port 8000 --no-access-log
```
Confirm actual Railway IPv6 private-network routing and signed run/cancel with disposable synthetic account. Configure sleep only after verifying a request can wake service; no background database polling. No scheduled watch activation without explicit scope.

## 6. Hosted smoke and controlled UAT
Owner executes against the authorized environment, not this PR's public CI. Use local TLS-verified HTTP client and never save cookies, passwords or contact data to public logs:
```bash
curl --fail --silent --show-error https://leads.komodoworks.com/ready
curl --fail --silent --show-error https://leads.komodoworks.com/auth/mode
test "$(curl -s -o /dev/null -w '%{http_code}' https://leads.komodoworks.com/v1/accounts)" = 401
```
Expected auth mode: komova_session. In browser: allowed admin sign-in, wrong subject denied, pending password-change denied, session/CSRF, logout, token revocation, expired session, unauthorized request/CSV/MCP denied; no legacy fallback. Run company-only request, then separately approved synthetic contact request: selection, filters, progress, failure/retry, cancellation, reviewed evidence and 57-column export. Test cross-user isolation, review grants, private wake/replay and idle/sleep/wake. Connect each intended remote MCP client explicitly and exercise tools/list and authenticated request operations; local protocol tests do not establish remote client compatibility.

## 7. Private benchmarks and actual acceptance
Do not commit raw reference or labels. On private disposable approved databases, preserve a clean cold graph and disjoint holdout; ensure no historic answer leakage. Execute scripts/full_cro_regression.py under its documented explicit opt-in, verify two source refresh cycles and one restart/failure recovery. Keep external credentials out of CI. Use lead_engine.contact_benchmark prepare/run/freeze/evaluate and lead_engine.benchmark_adjudication for independent reviewer/ledger scoring; never substitute manual research or synthetic counts for actual benchmark acceptance. Capture per-field and joint scores, unknowns, source receipts, precision/recall, spend and output hash. Treat blocked credentials as blocked, not passed.

## 8. Recovery / rollback / release sign-off
If readiness, authentication, integrity, budgets, or acceptance fails, stop new research, revoke affected source access and stop worker. Revert to last approved immutable service image only if schema-compatible; otherwise restore independently encrypted backup/PITR into a new isolated database, verify migration version, grants, counts, source hashes and recovery target, and replay later suppression/deletion ledger before serving. Never overwrite the active database blindly or promote resurrected data. Verify actual RPO/RTO, no suppressed data reappearance, spend ledger and read-only review before reactivation. Preserve old instance for controlled rollback subject to retention policy. Record actual deployment IDs, approved revision/image, EU region, auth/role checks, live source receipt hashes, independent backup/restore and benchmark evidence. Production activation and merge remain explicit owner decisions.


## 9. Off-service suppression ledger (owner maintenance)
After every suppression and before backup rotation, export the canonical ledger to a private, independently retained location. Preserve the previous file and hash; an export from an older database must not discard newer suppressions. Retain the printed SHA256 separately in the trusted backup inventory. Inject the maintenance DSN privately as KW_SUPPRESSION_MAINTENANCE_DATABASE_URL.

```bash
umask 077
python -m lead_engine.suppression_ledger export "$NEW_LEDGER" --previous "$PREVIOUS_LEDGER" --previous-sha "$PREVIOUS_LEDGER_SHA"
```

For the first ledger omit both previous arguments. Protect the file and hash as pseudonymous data. Before exposing any restored database, stop serving/collection and inject the restored isolated database's maintenance DSN:

```bash
python -m lead_engine.suppression_ledger replay "$LATEST_LEDGER" --sha256 "$TRUSTED_LATEST_LEDGER_SHA" --confirm-isolated-restore
```

Verify the returned count and denied intake, and test all downstream projections before activation. Stop if the ledger or trusted hash is missing, if replay fails, or if any suppressed identity is visible. This does not replace actual erasure, retention enforcement, deletion of exported copies or tested off-service backup procedures. Never run replay against the active database.

## Optional Komova title research

Keep this stage disabled until the existing release, access and source approvals are in place. Apply migration `0013_title_research` and reconcile `deploy/roles.sql` before updating the contact worker and API. Verify the API principal can select progress columns but cannot select `payload`. Only the restricted contact worker writes these rows. The restricted reader serves live projections.

1. Configure the existing contact reader, private worker and signed wake secret as above. Delegation needs `KW_MCP_ENABLED=1` and `KW_KOMOVA_CHAT_MCP_ENABLED=1` on KLI and `KOMOVA_LEAD_MCP_ENABLED=1` on Komova. Use a mapped owner account. Leave existing access controls enabled.
2. On the worker, set `KW_KLI_QUOTA_PATH` to a persistent private SQLite file on a writable volume (mode 0600) if enabling search. Use one worker and retain the volume across releases. Keyless providers are limited to `mwmbl`, `parallel`, `you` and local `searxng`. Only list providers approved for company and job-title queries. No paid fallback exists.
3. Set the same `KW_KLI_RESEARCH_APPROVAL` JSON on the API and worker using a real approver, scope reference and future UTC expiry. The following expired example keeps external search and MX off.

```json
{"approved_by":"example owner","permission_ref":"example scope","expires_at":"2000-01-01T00:00:00Z","providers":[],"per_company":3,"max_queries":50,"mx":false}
```

4. Verify `tools/list` advertises `identity_v2` only for an enabled owner. Start with one synthetic request and a reviewed domain and first-party page. Check separate workbook tabs and cancellation. An empty provider list permits only local analysis of eligible collected pages with reviewed graph context. With approved providers the limits are 1–5 batches per company, 1–100 per request and a 180 second dispatch window, subject to provider quotas. Optional `mx` allows domain routing checks during managed search.
5. To disable, remove the approval from both services and restart them. Cancel active requests first. Live rows expire at approval expiry or seven days, whichever comes first. The next enabled title wake scrubs expired payloads and retains retry receipts. Saved copies in Komova follow chat-file retention. A blocked or interrupted request may need operator review. Repeated wakes never retry reserved title lookups.
