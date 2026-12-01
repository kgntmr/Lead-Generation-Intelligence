# Integrated v0.3 wave — engineering handoff and release gates

Base on PR #1 corrected commit (or verified merge descendant). Freeze source/identity/financial scope, verification, storage and deployment decisions before coding. Keep a single integrated implementation PR unless a component is genuinely independently mergeable or materially risky. Owners below partition file responsibility, not separate PRs. Run one final consolidated verification pass; local development checks for debugging are fine. Production activation is separately gated; green synthetic CI is necessary but not sufficient.

## Work breakdown

| Cluster | Code ownership | Deliverables and dependencies |
|---|---|---|
| A — sources | `acquisition.py`, `worker.py`, `sources/`, `config/` | Strict typed policies, gateway, snapshot store, pagination and real adapters, dynamic discovery queue, evidence parser + source-health UI contract; uses D schema and E import |
| B — verifier | `provider.py`, `verification.py`, `contact/` | Provider contract, normalized statuses, safe budget and dispatch, controlled mailbox evaluator; uses A egress and D restricted tables; disabled by default |
| C — semantic | `semantic.py`, `intelligence.py`, `graph.py`, `search/` | Company-only projections, outbox, real model manifests, FTS/pgvector/ANN/RRF, relevance tests, dated event hypotheses; uses D migrations and E corpus |
| D — storage/security/recovery | `store.py`, `production_store.py`, `migrations/`, `privacy/`, `backup/` | Roles/grants/RLS, immutable provenance, versioned data policies, review/audit, outbox, suppression and erasure, backup and restore, compatible migration |
| E — bulk ingest | `ingestion.py`, `bulk/`, `benchmark/` | DuckDB staging + COPY merge, explicit compatibility counts, repeat/recovery, actual private CRO run, scale perf; uses D data model |
| F — deployment/UX | `api.py`, `static/`, `deploy/`, `.github/workflows/` | OIDC BFF, role-checked API, evidence and source UX, private Compose, security scans, stage/prod approval gates, runbooks |

Architecture dependency: D schema/permissions + A acquisition/receipt contracts + E bulk staging contract are shared foundations. Freeze these contracts together; then implement A/B/C/E/F concurrently where file ownership permits. Integrate with D before final verification. Preserve v0.2 CLI and graph export compatibility or explicitly version breaking interfaces with migration instructions. Do not fork the canonical store or introduce redundant queues. New runtime dependency only with licence, lockfile, reason and test.

## Required CI/CD jobs

| Job | Inputs | Acceptance evidence |
|---|---|---|
| unit-contract-security | synthetic fixtures | All prior tests + new unit/property tests; exact source and policy contracts; validation rejects malformed inputs; origin/identity/temporal tests; provider classification; no outbound network in fixture runs |
| postgres-pgvector | disposable real PostgreSQL 17 + pinned pgvector | Upgrade empty and representative v0.2 snapshot; idempotent migration, actual roles/grants/RLS, no leaks, set-based ingest/replay, jobs/fencing, FTS/ANN/exact parity, erasure and indexes |
| browser-oidc-e2e | real Chromium, disposable Keycloak, synthetic DB | Login/PKCE/session, denied roles/expired tokens/logout/rotation/CSRF, dossier/review/search/graph/source health, suppression propagation, reviewed export |
| restore-drill | disposable database, encrypted test backup, simulated WAL changes | Backup then recover to chosen point in time, validate restored data and roles, replay latest suppression ledger and prove no resurrected export or outbound job |
| performance | fixed synthetic seed and hardware report | Existing 5k test + 100k synthetic, 25 reader concurrency, cold/warm metrics, exact/ANN recall, loader throughput/memory, no baseline regressions |
| supply-chain | locked dependencies + pinned container images | Ruff/type checks proportional to new code; Gitleaks, OSV/pip-audit, Trivy, SBOM, no critical unresolved vulnerabilities or new secrets; explicit reviewed exception for other findings |
| package | all above successful | Reproducible wheel/image, dependency lock/manifest, image smoke with real DB migration and authenticated health; immutable image digest |
| staging-deploy | merge commit digest, environment approval | No production credentials, restricted network; separate migration job; deployed digest, IdP login and ready checks, restore drill, worker disabled until authorised |
| production-deploy | owner approval, private live gate report | Reuse exact tested digest; backup before migrate; no public database, no open admin endpoints; smoke and rollback record; no auto deploy or unapproved spending |

CI uses no real contacts, real private dataset, private benchmark labels, production credentials or network fetches of arbitrary content. Public model artifacts if needed must be pinned and licence-reviewed; prefer synthetic vectors in PR and run full model evaluation in private approved job. Test dependencies and public models can use approved download paths only. No `pull_request_target` execution of untrusted code with secrets; no fork access to self-hosted private runners. Use minimal workflow permissions, pin third-party Actions by immutable SHA, keep release artifacts free of research data. Require tests to fail when mandatory service is missing (not silently skip). Reports must tie to exact commit, image/model/data hashes and environment.

## Gate matrix for real-world readiness

| Gate | Mandatory completion criteria | Current result |
|---|---|---|
| G0 baseline | Verify PR #1 ancestry + green CI, archive previous regression, capture current schema | Prior run all five successful; merge state must be checked before implementation |
| G1 live acquisition | Source contracts approved; CRO registry and filing retrieval, EPA, GLEIF, TED live fetch validated; first additional industry list/approved company pages; genuine source responses, at least two refresh cycles each, replays and failure/recovery, attribution and provenance | Not run; docs located |
| G2 company/financial qualification | Original source hashes match reference; full PG import; data and row-count reconciliation; separate distinct-company count; no false qualification; review sample and separate newly discovered accounts | CSV oracle calculated, DB regression not run |
| G3 independent verifier | Provider contract/DPA/credits/credentials; controlled labels; real authorised API result; budget guards, catch-all unknown, blocked and transient states; no test send or automatic outreach | Not run; provider not configured |
| G4 semantic | Two pinned real models + baseline; exact vs ANN tests under filters; fresh relevance labels; quality/resource benchmark; suppression in vector projections | Not run; optional scorer only |
| G5 database and privacy | Real runtime grants/RLS; secure role/session mapping; suppression/erasure propagation; old-source replay and restoration negative tests | Prior PG integration only |
| G6 recovery | Encrypted independent backup and WAL, isolated restore, verified RPO/RTO, suppression ledger replay; restart/reconciliation runbook | Not run |
| G7 deployment | Explicit host/cost approval; private staging; real IdP/MFA; no public DB/admin; immutable image; migration/rollback; owner smoke approval | Build passed, deployment not run |
| G8 commercial benchmark | New company discovery cohort, independent source review, disjoint fresh contact holdout if approved; baseline vs combined method, coverage, precision, source yield, actual cost | Old 47 contacts regression only; fresh labels pending |

Only declare **company-only production pilot ready** when G0,G1,G2,G4,G5,G6,G7 pass, with G8 company cohort reviewed. Named-contact/verifier feature remains off until G3 and relevant G8 contact gates separately pass. Explicitly flag missing optional features; no "complete production" claim if a requested capability is blocked.

## Acceptance metrics (proposed, not achieved)

* Source fidelity: 100% accepted facts with source receipt/locator; no unsupported facts admitted; no unapproved fetch or provider calls; count 304/replay separately; >=95% successful scheduled eligible jobs within refresh window during pilot, report outages and denominator.
* Company discovery: 500 candidate accounts not preseeded as a target, review >=100 stratified by sector/county/size unknown. Report unique new vs existing, fraction resolved, provisional vs qualified, unsupported finance/employee fields, and source yield. Every qualified record has period/scope-compatible actual evidence. Never optimise by treating unknown as pass.
* Identity: no wrong automatic merge in adversarial tests; reviewed held-out precision/recall with duplicate and subsidiary negatives. Preserve same-name collisions and stable IDs.
* Contact: historical 47 benchmark only regression; new disjoint group holdout >=100 if permitted; freeze candidate output before labels, count top-1/top-k including abstentions; assess current role association separately; published vs inferred and independently verified statuses distinct. Report Wilson or bootstrap intervals, no arbitrary 75% promise. Provider tests use authorised controlled addresses; provider label not independent ground truth for itself.
* Retrieval: 100+ group-disjoint judged company queries if feasible; nDCG@10, precision@10, recall@20 on judged pools, novelty, exact-vs-ANN recall >=0.95 proposed, p95 <=250 ms at 25 concurrent reads on 4 vCPU/16 GB declared pilot host; hybrid adoption proposed +0.03 nDCG absolute and no safety regression. Compare model dimensions, index size/build time, CPU/RAM. If no measurable improvement retain FTS/exact.
* Bulk: reference manifests exact match; 829,421 total company rows, 21,363 sector candidate rows, 21,362 distinct IDs, 230,410 filing rows, 13,089 linked unique filings. Full PG import <=10 min proposed, replay <=60 s, memory <=4 GB, on declared 4 vCPU/16 GB SSD; report actual. New snapshots get new baseline, not forced historical counts.
* Recovery: pilot target RPO <=15 minutes, RTO <=2 hours; validate with real clock and restored dataset. No leakage/resurrection; 0 unauthorised egress/paid requests. Financial/host costs tracked separately from enrichment spend.

## Owner activation inputs (not required for code build)

1. Approve named source versions and allowed fields; confirm source reuse rights and privacy notice/lawful-basis/retention/channel rules. Review exact endpoint not just publisher name.
2. Provide access to approved internet-enabled runtime; use the existing supplied CRO files privately. No public repo datasets.
3. Decide whether independent mailbox verification may be activated; provide processor approval, credential via secret store, controlled mailbox labels and hard cost ceiling (zero until approved).
4. Provide human-reviewed semantic query relevance and fresh contact benchmark labels through restricted evaluator only. No real labels required for synthetic CI.
5. Choose staging/production host, EU location, cost ceiling, domain/VPN, operator MFA and backup target. Do not place deployment secrets into chat or public repository. Production activation explicit.

Publish a release dossier with commit/image/manifest hashes, job links, PASS/FAIL/BLOCKED/NOT RUN per gate, deviations, real pilot counts and limitations, security findings, restore and rollback evidence, source policy versions and operator approvals. Any blocked real dependency is disclosed, not simulated as a pass.
