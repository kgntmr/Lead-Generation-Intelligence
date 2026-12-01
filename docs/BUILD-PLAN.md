# Build plan — KomodoWorks Lead Intelligence Engine v2

This is an implementation handoff, not a status report for completed work. Read SYSTEM-DESIGN.md and SOURCE-REGISTRY.csv first. Preserve the existing prototype as a regression reference; no changes have been applied to it. Do not copy real business contacts or uploaded datasets into Git. All decisions described here are proposed defaults, subject to founder approval, particularly collection and retention of named contact data.

## Wave 0 — freeze decisions and establish boundaries

Before implementation, confirm the internal-only purpose, Republic of Ireland scope, company-vs-group qualification rule, source-use review process and zero paid spend. Set up an internet-enabled isolated development environment; source terms and permitted fields reviewed separately. Use the existing CRO files locally with checksum manifest. Pin the environment and produce an SBOM. Prepare synthetic fixtures and hold the original BetterContact export in an evaluator-only location. Do not move benchmark answers into enrichment fixtures.

**Gate:** approved ADRs, source policy, privacy assessment/notice plan, representative test fixtures, no secrets or personal data in Git. Unknown permissions default to disabled. A source may be researched but must not be automatically collected until approved.

## Wave 1 — company discovery, canonical store and evidence foundation

Architecture is coupled: implement as one coherent wave with cluster ownership internally and one PR after integration. Avoid a migration PR that leaves the canonical model unusable or a separate incomplete graph. Subdivide only genuinely independent/risky changes. Run one proportional final integration/verification pass.

| Cluster | Ownership and deliverables |
|---|---|
| A — persistence | PostgreSQL migrations, canonical legal/trading/site/account identifiers, claim/evidence model, source and run tables, suppression mechanism, append/supersede/retract semantics, data deletion. |
| B — ingestion | DuckDB staging/Parquet, supplied CRO ZIP and financial CSV adapters, manifests, schema/data checks, deterministic snapshot diff, permitted EPA and selected food or procurement adapter. |
| C — resolution | Exact identifiers, company name/alias candidates, source-scoped IDs, conservative matching, review queue and reversible merges. |
| D — qualification | NACE and actual business activities, location/scope gates, financial unknown/provisional/qualified states, explicit fiscal period/revenue/staff thresholds, manual evidence intake. |
| E — operations | Private CLI/API, source policy enforcement, secure fetch boundary, jobs/idempotency and basic health/coverage reporting. |
| F — graph | Relational graph projection, stable IDs, bounded company dossier and GraphML/JSON export, suppression-filtered graph. |

**Gate:** reproduce CRO counts from local input manifests; preserve original fields and unknowns; no false automatic merge in adversarial fixtures; validate current and historical legal records; verify group/threshold cases; prove blocked source handling and snapshot replay idempotency; run one approved live adapter with recorded evidence. Produce independent discovery sample (proposed 500 candidate universe, not 500 qualified accounts). Select manageable review sample. At least one end-to-end account dossier from independent sources. No named contact automation until policy approved.

## Wave 2 — contact intelligence and enrichment

Keep tightly coupled evidence, pattern, scoring and verification work together. Do not regress prior baseline; preserve old scoring order as comparator. Implement source policy checks before every collection.

| Cluster | Ownership and deliverables |
|---|---|
| G — research planner | Typed tasks, adaptive waterfall + bounded parallel fetch across complementary approved sources, budgets, source yield, cache, failure states. |
| H — mining | HTML structured blocks and links, PDF page/table extraction, minimal evidence excerpts, optional sandbox OCR; parser validation, untrusted text handling. |
| I — identities and contacts | Current role taxonomy, person/employer associations, mail-domain claims, general and named professional channels, conflict queue and retraction on role changes. |
| J — inference | Evidence-backed domain conventions, max three candidates, abstention, explicit origin and date, duplicate/collision tests, consensus across origin families. |
| K — verification | Syntax, DNS/MX with null-MX/implicit-MX/error states, TTL cache; provider interface + mock tests; no live mailbox calls without separate approved provider and budget. |
| L — safety and export | Channel eligibility, suppression pre-collection/pre-export, reviewer UI, protected contact values, no outreach automation, separate review and actionable exports. |

**Gate:** 47-contact regression matches reported with unchanged denominator and isolated answer store; fresh group-disjoint holdout frozen before research; all published claims have locators; no inferred addresses marked verified; role/domain conflicts and catch-all unknowns handled correctly; review and correction invalidate downstream outputs; prove privacy deletion and suppression through graph, cache, search and export. Live DNS from authorised runtime tested; if not possible report blocked, not pass. Independent mailbox verification optional until separately approved; if absent, never advertise verified inbox coverage. Report coverage/precision and false associations rather than promise recovery.

## Wave 3 — expanding knowledge graph and business intelligence

| Cluster | Ownership and deliverables |
|---|---|
| M — additional adapters | Procurement, planning, company/industry directories, news, case studies, financial public evidence. Prioritise by observed marginal yield; permissions reviewed one by one. |
| N — graph discovery | Two-hop company-only traversal, supplier/distributor/parent/site relationships with source claims, bounded deduped queue; novel account discovery and segment coverage. |
| O — event intelligence | Normalise event type, occurred/announced/observed date, current stage, origin-family dedup; hypothesis generator with cited signal and counterevidence. |
| P — ranking | Separate ICP, commercial priority and channel status; evidence-backed rule scores, decay, comparison against simpler baseline; feedback with versioned labels. |
| Q — operator experience | Private FastAPI and React/Cytoscape.js graph explorer, dossiers, evidence drill-down, review queue, CSV export and source health, weekly lead view. |

**Gate:** graph paths trace to accepted source claims, no inferred edges promoted automatically, graph discovery contributes independently new eligible companies, signal facts vs hypotheses visually and programmatically distinct, pending events not labelled complete. Compare lead quality and reviewed researcher time against simple directory baseline. Validate auth, pagination, deletion, suppression and formula-injection prevention. No mandatory semantic/LLM component until evidence of benefit.

## Wave 4 — production reliability and continuous maintenance

Implement scheduler (Prefect or simple local scheduler initially), incremental refresh, event-driven invalidation, encrypted backup/restore, monitoring, job replay, policy/terms expiry checks, retention enforcement and alerting. Self-host locally first; optional EU hosting only after deployment owner approval. Add semantic search/pgvector only if retrieval benchmark justifies; link prediction only as proposal engine. No automated contact outreach, purchases or export to a third party without approval.

**Gate:** live source integration tests on approved adapters; replay without duplicated claims or paid calls; backup restore + suppression replay; source failure leaves last good data flagged stale; deletion/opt-out exercised; budgets halt correctly; latency/throughput/cost measured in pilot; security and dependency review; fresh benchmark report; operator sign-off. Production readiness is not inferred from passing synthetic tests.

## Suggested repository structure

```text
lead-intelligence/
  docs/                    # ADRs, source policies, schema and runbooks
  src/lead_engine/
    domain/                # entities, claims, temporal model
    storage/               # repositories, migrations, graph projection
    ingestion/             # source registry, adapters, snapshots
    resolution/            # legal/company/person resolution
    qualification/         # financial and ICP rules
    enrichment/            # planner, discovery, extraction, patterns
    verification/          # syntax/DNS/optional provider
    intelligence/          # traversal, signals, ranking
    compliance/            # retention, suppression, permissions
    orchestration/         # jobs, schedule, budgets, telemetry
    api/                   # private operator endpoints
  ui/                      # graph and evidence review
  tests/{unit,contract,integration,e2e,security,benchmark}/
  config/                  # policy schema, example source registry
  fixtures/                # synthetic and permitted redacted examples
  migrations/
  deploy/                  # local-first compose/config; no automatic deployment
```

Keep immutable raw source snapshots and real contact data outside repository, in encrypted access-controlled storage. Benchmark evaluator must be a separate process and permission boundary, not a flag exposed to discovery workers. Do not ship original vendor data in test fixtures or use it for production seeding if rights are unclear.

## Benchmark protocol

1. Record source policy, date window, input hash, version lock, sector/size/county sampling and spend budget before execution. Use new accounts and hold out entire company groups to avoid learning their email conventions from benchmark answers. Permit independently published employee pattern observations only from allowed sources, not benchmark answers.
2. Separate two tests: autonomous discovery (no predefined company names) and contact recovery (approved names/company/domain as inputs, answer columns withheld). The 47 old contacts are regression only. Target a fresh labelled contact cohort of 100 or more if lawful independent labels are available, report actual sample size and uncertainty. Financial review cohort initially up to 100. Do not buy benchmark data without approval.
3. Run baseline and ablation with equal source access/budgets and fixed seed. Record exact candidates before evaluator reads answers; hash outputs. Measure top-1 and top-k, published exact match, independently checked mailbox status, false identity association, sector eligibility, freshness, novel qualified account yield and reviewed useful opportunities per hour. Include abstentions in denominator, report coverage by field and confidence, avoid conflating BetterContact match with truth. Compare benchmark labels with independent evidence if permitted; correct label errors transparently.
4. Store benchmark artefact, code version and evaluation report separately. Adopt new ranking only if materially improves held-out precision/coverage without safety regression; do not tune on test cohort. If live network/provider access fails, publish blocked status and partial results, not simulated success.

## Operator inputs and blockers

Already available: prototype ZIP, supplied CRO company snapshot and 2024 filing index, prior benchmark and earlier research sources. Nothing else needed to finalise design. For build/live use: authorised internet-enabled machine, source-policy approval, privacy notice/assessment and retention policy, separate unseen benchmark labels, optional permitted search endpoint. Decide if company-level contact channels are sufficient when direct professional emails cannot be responsibly obtained. Optional CRO documents or mailbox verifier require explicit cost ceiling and processor/access review. No assumption of external credentials or subscription. Financial qualification remains the biggest acquisition constraint; source coverage and mailbox verification remain unmeasured. No automatic external sending or marketing.
