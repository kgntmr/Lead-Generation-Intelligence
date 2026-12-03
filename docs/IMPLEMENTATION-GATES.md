# Integrated production implementation and acceptance gates

Repository baseline: e5e93225f74c414089be57dcc91e358165671a93. This is a proposed plan, not completed implementation. Read PRODUCTION-DESIGN.md and the machine-readable registries before editing.

## Architecture freeze (owner gate)

Confirm private internal Ireland-first scope; 20–249 staff and EUR5m annual turnover on compatible reporting scope; proposed financial and contact freshness; source access reviews; zero paid acquisition; private storage and no automatic deployment/outreach; lawful basis and privacy review before named-contact processing. Freeze ADRs for PostgreSQL single truth, evidence/claim model, source policy, modular monolith, typed durable jobs, independent verification, semantic retrieval, and private UI. Decide runtime/deployment separately from code approval. Keep the existing public repository free of all private data. New source rows are discovery candidates, not authorisations. Establish source policy owners and reviewer roles. Do not invent benchmark labels. No credentials in agent prompts.

## Integrated implementation wave

After freeze, execute the tightly coupled code as one wave, with internal cluster ownership and shared interfaces. One consolidated PR unless an independently mergeable/risky boundary truly requires a split. One final proportional integrated verification pass; run focused tests during implementation as needed. Do not gate every internal section on a redundant verification ceremony.

| Cluster | Ownership | Acceptance evidence |
|---|---|---|
| A Persistence | SQLAlchemy models, migrations, legacy adapter, PostgreSQL jobs/outbox, storage repositories | Fresh migration + upgrade + replay; original data count/claim equivalence; concurrent writes; strict constraints; no runtime owner privileges |
| B Acquisition | policy loader, CKAN/CRO, TED, EPA, permitted HTML/RSS adapters, fetch gateway, snapshot storage, parsing and schema quarantine | versioned source approval; synthetic API fixtures; redirect/SSRF/zip-bomb tests; conditional requests; checkpoint recovery; no unapproved fetch |
| C Identity/qualification | identifiers, aliases, legal/trading/site/account crosswalk, entity review, financial and freshness gates | exact-ID and alias cases; conflicting CRO veto; scope mismatch; unknown/stale; range and FX edge cases; reversible merge |
| D Contact | role discovery, waterfall, bounded parallel workers, document spans, professional channel extraction, pattern confidence | current employer/domain gates, association review, provenance, source-family dedup, pattern abstention, missing results, suppression race |
| E Verification | DNS resolver, provider adapter interface, cache, statuses, budget/reservation and idempotency | owned fixture DNS cases; valid/invalid/catch-all/blocked mock responses; no paid calls; provider disabled; no inference promoted |
| F Intelligence | graph expansion, hybrid search, company-only embeddings, signal extraction, time-aware hypotheses, ranking | bounded graph, retraction invalidation, no guessed factual edges, dedup and stage/time tests, retrieval evaluation vs baseline |
| G API/UI | API schema, OIDC/RBAC, review workflow, React table/dossier/graph/timeline/operations views | object and field authorization, CSRF, cursor bounds, real browser smoke, keyboard paths, no restricted contact exposure |
| H Operations | deployment, secrets, CI, metrics, backups, retention, privacy/export workflows, security scanning | local Compose health, restore rehearsal, suppression replay, sanitized traces, SBOM, threat tests, no auto deployment |

Internal dependency ordering: A policy/storage contracts -> B/C -> D/E/F -> G/H; overlap only where stable contracts permit. Integrate once. Optional verifier live activation is separate from merged code and requires owner/policy/budget approval. If there is no approved external verifier, mock contract passes do not qualify as live verification. Same for live public-source acceptance. A code release can be marked offline-ready while production gates remain blocked.

## Proposed repo additions (adapt to existing module names)

```
config/source-policies/       # versioned policy examples; runtime approval store private
config/policy.production.example.json
src/lead_engine/domain/      # typed entities, claims, temporal model
src/lead_engine/storage/     # SQLAlchemy, repositories, private blob store
src/lead_engine/acquisition/ # policy checks, adapters, secure fetch, parser contracts
src/lead_engine/jobs/        # durable queue, leases, budgets, scheduler/outbox
src/lead_engine/resolution/  # exact identity + candidate matching + reviewed merges
src/lead_engine/contacts/    # role evidence, patterns, ranking, verifier adapters
src/lead_engine/intelligence/# expansion, event taxonomy, semantic/lexical retrieval
src/lead_engine/api/         # FastAPI dependencies and routes
src/lead_engine/compliance/  # retention, suppression, deletion and exports
migrations/                 # Alembic revisions
ui/                         # React/TS, graph, table, evidence review, accessibility
tests/{unit,contract,integration,e2e,security,benchmark}/
deploy/                     # local/private Compose, health and migration scripts
```

Keep old CLI interfaces or documented compatibility wrappers; migration from SQLite is explicit rather than automatic destructive conversion. A separate evaluator has read access to frozen candidates and labels; discovery workers cannot read answers. No private benchmark in Git.

## One final integrated verification pass

1. Static checks and reproducible dependency installation: Python/JS lockfiles, Ruff, mypy target modules, UI typecheck/lint, secrets scan, dependency/containers/SBOM/licence review. Pin versions and CI actions; document exceptions.
2. Unit/contract: synthetic legal, financial, DNS, policy, identity, document and event fixtures. Negative controls: incompatible legal identity, alias collision, shared domain, stale employment, inference without evidence, missing turnover, grant/contract mistaken for revenue, group mismatch, wrong-country site, mirrored evidence, denied fetch, caught injection, superseded claim.
3. PostgreSQL integration via disposable Testcontainers/CI service: fresh Alembic upgrade, representative legacy migration, repeated import, actual DB constraints, concurrent claims and upserts, competing job leases/fencing, expired lease, outbox atomicity, source checkpoint crash/recovery, restricted-role RLS, backup/restore and privacy purge. Verify no SQLite-only fallback in integration tests.
4. Security: source-policy deny by default, DNS rebind and redirect to internal/metadata, IPv6 and mapped addresses, oversized compressed response, malicious PDF/HTML, cross-object ID substitution, contact field leakage, CSRF, session revocation, unauthorised exports, CSV formula injection, logs/traces, retention/suppression after restore. Test the real egress boundary and browser subresources, not merely URL regex. No live offensive testing of third parties.
5. End-to-end: approved synthetic source -> snapshot -> typed claim -> review -> account assessment -> contact candidate -> verification mock -> signal -> graph -> API/UI -> reviewed export -> suppression -> verify no resurfacing in cache/search/graph/export. UI screenshots/keyboard checks, bounded rendering, private storage. Real live adapters in separate explicitly approved pilot with small limits.
6. Regression and independent evaluation: process supplied CRO snapshot locally, compare previous counts with same input/policy; explain changes. Freeze all candidate files before scoring. Report vendor agreement for 47 historical contacts (27/45 top-1, 29/45 shortlist baseline) separately from new group-disjoint holdout; no tuning on held-out data. Distinguish published contact association, inferred, provider valid and independently confirmed. Test independent verifier on owned/consenting known existing/non-existing/catch-all mailboxes and report unknown outcomes. No messages to unrelated prospects.
7. Operability: approved live source can be polled, repeated snapshot no duplicate, source outage preserves last-known-good stale projection, expired policies stop work, quotas stop at zero, restore tested, monitoring alerts observed, deployment owner sign-off. Fail closed when optional components unavailable; output explicit blocked status.

## Measurement gates (proposals, not outcomes)

| Measure | Initial pilot target / rule |
|---|---|
| Provenance | 100% of accepted facts have source locator, date, origin and policy |
| Automatic false identity merges | 0 in adversarial fixture set; report held-out precision and review burden |
| Prohibited source, suppression, inference promotion | 0 in negative tests |
| New company discovery | 500 unseen candidate accounts, stratified across sectors/counties, evaluate actual yield |
| ICP qualification | Human-review sample of up to 100, report verified eligibility and unknown financials separately |
| Contact recovery | New group-disjoint cohort target >=100 labelled contacts only if lawfully available; report exact top-1/top-k, publication association, precision, coverage, confidence intervals, abstentions |
| Mailbox checks | Separate controlled truth-set confusion matrix + coverage, catch-all never guaranteed; 0 unauthorised third-party probes/paid requests |
| Semantic discovery | Precision@20/Recall@K/nDCG@20 vs filtered lexical baseline; report reviewed novel ICP yield; enable only if improves |
| Buying signals | Reviewed event factual precision, duplicate rate, relevance and age; report useful opportunities per researcher-hour |
| Freshness | Each accepted fact has next review policy; pilot >=95% due approved jobs processed within schedule window, measure actual |
| API | Propose p95 <500 ms for filtered lead page on representative 20k-account dataset, graph <=2 hops/200 edges; specify hardware and concurrency, measure rather than assume |
| Jobs | No lost accepted writes on replay/crash fixtures; no duplicate external requests after ambiguous response |
| Recovery | Proposed RPO <=24h/RTO <=4h on pilot; actual restore rehearsal required |
| Paid data | EUR0 by default; hosting/compute time tracked separately |

Compare ablations: CRO only; official + directory/company; waterfall vs adaptive parallel; graph traversal vs no graph; lexical vs hybrid; rules vs learning; published evidence vs inferred candidates; verifier conditional on approval. Equal quotas and dates. Record code commit, source versions, policy/model version, input hashes, sample selection and observed failures. Do not use prior vendor answers as pattern examples. Report cost per accepted claim, qualified account, actionable dossier and useful opportunity (include review time). No single aggregate success score should conceal missing revenue or invalid emails.

## Completion definition

Deliver code plus test artifacts, migration/runbook, source registry changes, production config example, source/access matrix, security findings, independent benchmark and documented limitations. Owner reviews one integrated PR with complete wave evidence. Merge/deploy only per explicit authorisation. No live integrations or production-ready label based solely on passing synthetic tests. If financial evidence, source permission, verifier or internet access is absent, mark corresponding gate BLOCKED and deliver safe working partial state.
