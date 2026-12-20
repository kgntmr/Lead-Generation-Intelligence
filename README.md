# KomodoWorks Lead Generation Intelligence

Local-first, evidence-driven Irish B2B intelligence. The goal is to identify Irish manufacturing, distribution and wholesale businesses with 20–249 employees and at least €5m turnover, then research relevant professional decision-makers and business opportunities. This repository is public code only; never commit live contacts, source snapshots, credentials or benchmark labels.

## Install and run

Requires Python 3.11+. From the repo root:

```sh
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
pip install -e '.[test]'
kw-leads init
kw-leads import-cro /path/to/companies.csv.zip
kw-leads import-filings /path/to/financial_statements_2024.csv
kw-leads stats
kw-leads resolve 'Example Limited'
kw-leads report --limit 100
kw-leads graph local/graph.json --limit 5000
python -m pytest -q
```

SQLite is the default local development database. The SQLAlchemy schema also targets PostgreSQL: install `.[postgres]` and configure `KW_DATABASE_URL=postgresql+psycopg://...`. PostgreSQL has not been integration-tested in this release. Schema bootstrapping is not a migration strategy; use a fresh database for this version. Single writer only.

The CRO financial index is metadata, not actual financial figures. Candidate accounts stay provisional until accepted dated, scope-compatible financial evidence is provided. Source and claim records are local; no automatic fetching, spending or outreach. `approve-local-source` authorises local import of a source snapshot only, not web crawling or GDPR compliance. The policy example is a design reference, not a loaded runtime policy. Consult `docs/SYSTEM-DESIGN.md`, `docs/BUILD-PLAN.md` and `config/SOURCE-REGISTRY.csv` before enabling new sources.

## Research workflow

See [Managed company search](docs/MANAGED-SEARCH.md) for the eight optional sources, local services, usage limits and paired trials.
See [Private research graph](docs/RESEARCH-GRAPH.md) for repeatable collection, duplicate review and role-guided search.

1. Import the CRO company and filing snapshots; names are matched conservatively by normalised legal names, with CRO number as identity. No fuzzy merge. Modern NACE 10–33 and 46 are initial candidates, not definitive sector qualification.
2. Use `entity`, `approve-local-source`, `claim` and `review` to register reviewed identities, employer links (`works_at`), mail domains (`mail_domain`), relationships and dated financial evidence (`qualification_evidence`). Evidence JSON comes from a local document, with a precise locator and source hash. See `kw-leads --help` and subcommand help.
3. For an explicitly approved named contact, supply a local JSON manifest with `person_id`, `company_id`, `first`, `last`, `domain`, `documents` (list of `source_id`, `path`, optional `stage`) and optionally `observations` (reviewed pattern examples). `kw-leads contact-research local/manifest.json --approve-named-contact` runs bounded sequential tiers with parallel local document extraction. Published candidates require association review; pattern candidates are inferred only. Results never mean delivery is verified.
4. `kw-leads verify name@example.org --dns` opts into live DNS only. No SMTP probes, mailbox enumeration, sends or paid provider calls. Catch-all remains unknown unless an approved verifier independently supplies a result.
5. `kw-leads graph local/graph.graphml --root ENTITY_ID` exports evidence-linked graph; `neighbors ENTITY_ID` traverses reviewed company relationships only. `suppress ENTITY_ID REASON` blocks normal resolution, claim intake, graph projection and contact research; existing exports and raw inputs must be handled separately. It is not a deletion service.
6. Run `kw-leads benchmark local/frozen_candidates.json local/private_labels.json` only in a separate evaluator environment. Both files are mappings keyed by opaque benchmark ID: candidate lists and reference email strings. Match is not mailbox validity. Keep prior 47-contact data private; use fresh holdout before tuning.

## Release boundary

Implemented offline foundation: evidence store, CRO adapters, qualification, reviewed relationships, graph exports, local HTML/text/PDF mining, bounded waterfall/parallel research, domain-pattern inference, ranking, opt-in DNS, synthetic tests and isolated benchmark function. Missing: live source adapters and search, financial statement retrieval, migrations, production API/UI, continuous refresh, semantic discovery, adaptive source scheduling, independent mailbox verifier, production-grade access/deletion controls and fresh external validation. See build plan for gates. No live service or outreach is enabled by this repository.

## v0.2 integrated pilot foundation

This version adds operational migrations, source approvals, scheduled/fenced jobs, capped HTTPS acquisition, company-only API and dashboard, lexical discovery with optional local sentence embeddings, rule-based commercial hypotheses and controlled verifier contracts. It is **not production-ready**: no live provider integration or paid calls, no full autonomous contact discovery, no 84 live source adapters, no production identity provider, no completed erasure/restore, RLS or full security audit. Existing local contact enrichment is preserved. The design documents are requirements, not claims of completeness. All runtime settings and research data remain private.

```sh
pip install -e '.[test,web,postgres]'
# Use a private database DSN; migrations run separately from the API.
alembic upgrade head
python -m pytest -q -m 'not e2e and not perf and not postgres'
python -m playwright install chromium
python -m pytest -q -m e2e
python -m pytest -q -s -m perf
# Set KW_TEST_POSTGRES_URL to a fresh disposable PostgreSQL database.
# KW_REQUIRE_POSTGRES=1 ensures absence is a failure, not a skip.
python -m pytest -q -m postgres
```

Use a separate migration role, then a least-privilege runtime role; the sample Compose setup is a loopback-only pilot and does not create/grant runtime roles automatically. Set private `KW_DATABASE_URL`, `KW_OIDC_ISSUER`, `KW_OIDC_AUDIENCE`, `KW_OIDC_PUBLIC_KEY` (PEM) and launch `uvicorn lead_engine.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log`. The dashboard uses an operator-supplied RS256 bearer token in memory; full OIDC login/rotation/revocation is deferred. Do not expose the pilot to the internet. TLS, restricted DB grants, external identity provider and backup/restore need independent deployment approval.

The runtime worker is default-deny. Copy the production policy example to a private path. Review exact endpoint, licence, data fields and purpose independently; only then set `live_execution_enabled` and explicitly approve an exact source URL using `kw-worker --policy local/policy.json --approve-source local/source-approval.json`. Required approval fields: `source_id`, `publisher`, `url`, `adapter`, `version`, `approved_by`, `licence`, `purpose`, `allowed_fields`, `expires_at` (timezone-aware ISO), `interval_seconds` (>=3600). Use a new source ID for a different URL. `kw-worker --policy local/policy.json --once` runs one job; omit `--once` for repeated polling. Live worker requires PostgreSQL. Run only one worker in this pilot; per-host distributed throttling and active source revocation coordination are not complete. Registry membership alone authorizes nothing. The five parsers are contract-tested (CKAN catalogue, GLEIF IDs, RSS titles, company-page metadata, synthetic normalized feed); neither linked URLs nor sources are automatically approved. CRO bulk ingest stays local. Raw HTML/PDF snapshots and more complete company/contact adapters are still to be implemented. Acquisition stores a payload hash and field locator, not full raw content. No SMTP probing or verifier requests. Controlled verifier outputs are always marked non-independent. Suppression hides current projections; it is not legal erasure.

Optional semantic mode: install `.[semantic]`, provision a reviewed local Sentence Transformers model outside Git, set `KW_LOCAL_MODEL_PATH` and `KW_LOCAL_MODEL_SHA256` (see `lead_engine.semantic.model_digest`). No remote model download; current bounded in-process ranking is a pilot, not pgvector indexed retrieval. Models and associated licences must be reviewed separately. Signals use reviewed observations with an unknown actual event date/stage unless separately documented; they are hypotheses, never confirmed purchase intent.

CI runs unit/contract/security tests, a real PostgreSQL service, Chromium browser E2E and a 5,000-company performance regression. Packaging/container build runs only if all four jobs pass. It creates release-candidate artifacts, not a deployed service. Full production gates remain in `docs/IMPLEMENTATION-GATES.md`. Dependency lockfiles, RLS, SBOM/audits, full restore and live validation are outstanding.


## v0.3 readiness wave (in review)

CRO bulk import replaces row-by-row writes with deterministic 1,000-row staging batches: SQLite executemany and PostgreSQL COPY. Actual original company ZIP and 2024 filing CSV were imported in a fresh private SQLite database in 7.283 seconds, with 0.063 seconds replay and 118,968 KiB peak RSS for the measured process. Reference: 829,421 company rows, 21,363 sector candidate rows, 21,362 distinct candidate registrations, 230,410 filing rows, 13,089 linked unique filings, 34,452 evidence claims. The full-volume PostgreSQL run remains outstanding; CI uses synthetic records.

Company-only CRO live intake is an explicit private operation: python -m lead_engine.live_cro --approval local/cro-approval.json --private-root local/snapshots --live. Approval is an exact dataset/resource URL, approved_by, timezone-aware expires_at, CC-BY-4.0 licence and company-only research purpose. No automatic source expansion or approval. The runtime verifies the CKAN package/resource identity and licence, downloads through pinned HTTPS with byte/deadline guards and keeps private checksummed snapshots and receipts. Other publisher live integrations, pagination, resource-change review and scheduled live cycles remain pending. The old v0.2 scheduler is still separately default-deny.

For the v0.3 PostgreSQL schema, provision PostgreSQL 17 with pgvector, then run alembic upgrade head using a migration administrator. Apply deploy/roles.sql as that administrator and privately provision non-owner login users granted kw_api or kw_worker (not both). Do not use database admin credentials in the API. RLS policies and column grants are company-only controls, not a complete privacy audit or erasure solution. The controlled verifier request ledger is not accessible to these roles.

Set KW_INDEX_MODEL_PATH and KW_INDEX_MODEL_SHA256 to a separately approved 384-dimensional local model, then run python -m lead_engine.index_worker --once (or continuously). The API uses persistent exact hybrid search when configured, with FTS/HNSW available for evaluation. Changes to claims, entities or suppressions invalidate documents in PostgreSQL. Real model comparison, relevance judgements and large concurrent ANN performance remain to be validated; default remains the existing lexical path.

Independent verifier adapter: lead_engine.independent.verify_once uses the ZeroBounce EU POST endpoint, restricted to operator-approved controlled addresses, with positive per-request budget and explicit processor approval, one reservation per claim/policy version and no automatic retries on ambiguous outcomes. No provider has been activated, no credentials provided, no requests sent. A provider assessment never means guaranteed delivery or lawful marketing.

For server-side Keycloak OIDC set KW_OIDC_ISSUER, KW_OIDC_CLIENT_ID, KW_OIDC_CLIENT_SECRET and KW_OIDC_REDIRECT_URI privately, configure an exact HTTPS callback, PKCE S256, client audience and realm roles kw-owner, kw-researcher, kw-reviewer, kw-sales, kw-auditor. Use KW_REQUIRE_PRODUCTION_AUTH=1 to reject missing session auth or unsafe database roles. Single instance only, in-memory opaque sessions, no tokens in browser storage, secure cookies and CSRF guards. Legacy bearer mode remains for local compatibility only. MFA, identity lifecycle/revocation, production deployment and real login verification are owner/staging gates.

CI includes synthetic 100k bulk benchmark, real PostgreSQL/pgvector/role tests, an encrypted logical dump/isolated restore and suppression-replay drill, and real Chromium + disposable Keycloak. This is not a PITR or live backup certification. CI retains no real company/contact data. Railway staging is a separate private project and must not be activated before secure credentials, region, exact digest, backup and identity settings are approved. Do not attach a public domain or enable named-data processing by default.

## v0.4 graph-only demand pilot
The dashboard now supports typed, durable on-demand requests against the existing canonical graph, target titles, bounded checkpointed scans, actor-scoped cancellation/resume, separate qualified/provisional results and reviewed company-channel fallback. Requests advance only on explicit API calls; the browser drives finite batches. The title taxonomy is the curated 29-concept seed, not a complete ESCO/O*NET import. Named contact processing, profile discovery, live research, watch scheduling, remote MCP, automatic worker wake and production deployment are not implemented/activated by this increment. A profile URL shape validator is not identity validation. No external service calls or costs. Use migration 0004 and reapply restricted roles before hosting. The public CI uses synthetic fixtures only. Do not equate graph-only results with independently verified live leads.


## v0.5 contact intelligence candidate

Migration 0005 adds request-scoped professional source bindings, fenced job references, durable wake records, per-domain quota and explicit expiring watch subscriptions. Register only reviewed exact first-party URLs with a documented permission reference through python -m lead_engine.contact_queue --approve-source PRIVATE_MANIFEST. Collection returns pending evidence, never automatic identity acceptance. Review with python -m lead_engine.contact_review --claim-id ID --reviewer REVIEWER using the restricted reviewer database login. Source revocation and suppressions are checked again at export. The 57-column Excel-safe export retains the original 20 headers, uses apostrophe-protected formula/phone cells, and keeps missing fields blank.

For private worker execution: uvicorn lead_engine.contact_worker_api:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log, only on the private Railway service named lead-contact-worker. Set a distinct strong KW_RESEARCH_WAKE_SECRET on API and worker, and the worker's own KW_DATABASE_URL. Explicit KW_CONTACT_PROCESSING_APPROVED=1 is required. Do not expose the worker publicly. The API wakes it using signed requests; no idle polling. With no approved source binding the request reports blocked_no_approved_sources. An operator can retry a persisted wake; the finite CLI does not need a browser.

Set KW_KOMOVA_AUTH_ENABLED=1 and KW_KOMOVA_ALLOWED_SUBJECTS to explicitly authorised Komova admin subject IDs; do not duplicate password hashes or JWT secrets. The fixed upstream is internal.komodoworks.com and browser origin is leads.komodoworks.com. This is delegated shared-credential login, not cross-domain single sign-on. Production deployment requires confirming the actual upstream endpoints and account security policy. Use KW_CONTACT_READ_DATABASE_URL for the separately provisioned contact-reader login. Keep all real sources, labels, secrets and prospect data private. Use separate contact-worker, reviewer and verifier credentials; never use the migration administrator in runtime services.

Taxonomy import accepts pinned ESCO CSV and O*NET TSV files (python -m lead_engine.taxonomy --help); imported labels are selectable custom exact titles, not blanket equivalences. The curated title aliases remain distinct. Independent mailbox calls stay explicitly budget/claim approved; contract fixtures never count as live assessments. Watch checks operate only on selected account scopes; scheduled checks need explicit cadence and a finite operator invocation (python -m lead_engine.watchlists --due). No broad monitoring or outreach.

Release status: a code candidate, not an assertion of live deployment or passing the 60% benchmark. Public CI uses synthetic records. Live source approvals, real data quality, authenticated Railway staging, full taxonomy/model evaluation and independently assessed mailboxes require separate observed acceptance evidence.


### Scoped multi-source discovery

Professional source approvals may now contain a `scope` object with
`publisher_kind` (first_party or third_party), explicit `paths` (no
whole-site wildcard), and `max_documents` (1–5). The approved seed must
be within those paths on one HTTPS publisher host. A third-party record
must explicitly establish the employer. The worker fetches and respects
robots.txt for scoped discovery, prioritises leadership and publication
links, and never fetches LinkedIn itself. Every HTTP fetch consumes the
existing durable quota, including the robots control request. HTML
structured data, bounded visible management records and text PDFs are
supported. All newly discovered professional observations remain pending
review. Each document's URL, hash and locator are retained. Results
distinguish document failures from full success. Existing exact approvals
remain single-document operations. No cross-publisher identity merge,
guessed email, direct mobile, or automatic permission approval is added.

Apply migration 0006_discovery and reapply deploy/roles.sql before using
the new scope table. Scope and source approval changes invalidate out-of-
scope export claims. This is a bounded permitted-source discovery engine,
not an unrestricted search-engine crawler. Live publisher approvals,
real-world discovery coverage, independent mailbox assessment, and the
BetterContact benchmark remain separate release gates.


### Open-web publisher discovery and live activation

The optional publisher search stage queries a permitted Brave or Parallel
search API with selected company names and generic professional-role
search terms. It is not limited to the existing registry of publishers.
It persists only stable URL locators, provider, rank and company/request
association, not result snippets or contact values. Every proposal remains
unapproved until an operator reviews the actual publisher, permitted paths
and processing purpose. No access-control bypass, profile scraping, guessed
contact values or automated permission grant is introduced.

Configure the worker's KW_PUBLISHER_SEARCH_APPROVAL with provider, approved_by,
permission_ref, expires_at, daily_limit, request_limit, free_credit_only=true,
provider_cap_confirmed=true. Supply the corresponding KW_BRAVE_SEARCH_API_KEY
or KW_PARALLEL_API_KEY through the private environment. Confirm the provider
contract and its free-credit hard cap before enabling. The local ledger limits
requests; it cannot enforce an external billing plan. No provider is enabled
by default. The dashboard owner may review discovered publishers using the
private reader connection, then activate a reviewed proposal with
python -m lead_engine.publisher_discovery --activate PRIVATE_MANIFEST
(the file contains candidate_id and the existing explicit source manifest).
Re-wake the same request to process newly approved bindings within its
original budget. Source proposals are not professional identity evidence.

Apply migration 0007_publisher_search and reapply roles before starting.
For the approved company-only CRO imports, the finite operator command
python -m lead_engine.live_cro --from-env --private-root PRIVATE_DIR --live
reads the existing KW_CRO_COMPANIES_APPROVAL and KW_CRO_FILINGS_APPROVAL.
The public-source CI regression can be requested with the temporary
[validate-public-cro] PR-body marker. It uses a fresh disposable PostgreSQL
database, actual public catalogue/ZIP/CSV downloads, and only aggregate
import/replay receipts. It never uses the private BetterContact file.
The contact benchmark remains a distinct private acceptance test; neither
publisher locator counts nor company-import tests establish contact accuracy.


### Multi-method email intelligence (migration 0008)

The earlier offline pattern helper is now integrated into the private contact
worker and the owner-only email-intelligence projection. The standard
57-column export remains observed-only; hypotheses never populate its email
column. The graph projection supports multiple independently reviewed exact
employer mail domains, separate reviewed website domains, fresh role evidence,
company-specific pattern learning, local reverse-email conflict detection, and
explainable ordinal ranking. Identical source content does not establish
independent corroboration. Duplicate names and contradictory addresses require
review. No parent-domain inheritance is assumed.

Use KW_EMAIL_INTELLIGENCE_ENABLED=0 to retain the old observed-only projection.
It defaults to enabled in the already approved private contact pipeline.
KW_EMAIL_DNS_ENABLED=1 enables bounded domain-only DNS checks in the worker;
KW_EMAIL_DNS_RESOLVERS optionally specifies up to three trusted resolver IPs.
No live DNS is performed by the owner GET route. DNS results are cached with
expiry and never imply that an individual mailbox exists. Optional
KW_EMAIL_RANK_WEIGHTS is a JSON object with the keys in email_intelligence.WEIGHTS
and integer weights 0–25. The ranking hierarchy takes precedence over scores.

An operator may separately review a website_domain claim and approve a source
with allowed_fields=["mail_domain_discovery"] and domain equal to that reviewed
website. Organization JSON-LD with an explicit company generic inbox yields
a pending mail_domain claim. The website itself is never treated as proof of
mail-domain ownership. Review the proposal before using the resulting domain.
For permitted leadership examples beyond selected target roles, an approval
may include pattern_examples together with role and email. This only broadens
the curated role vocabulary, not all staff or unrelated contacts. Existing
review workflow remains mandatory.

Run alembic upgrade head and reapply deploy/roles.sql. Derived pattern receipts
persist rule statistics and claim IDs, never inferred addresses. They expire
after seven days and are invalidated on evidence, suppression or source-policy
changes. The read-time projection rechecks source permissions and current
roles. The private endpoint /v1/lead-requests/{id}/email-intelligence includes
observations, hypotheses, provenance, conflicts and DNS/verification status.
To refresh receipts after review, re-wake the existing request. Do not send
hypotheses to an independent provider; the existing verifier accepts only
approved observed business claims.

The evaluator lead_engine.email_evaluation freezes output before reading
independent truth labels. Current truth accuracy is unevaluable when labels
are absent; fixture outputs cannot count as independently verified. Existing
contact_benchmark remains the historical vendor comparison. This change is
not evidence of a passing cold-start live benchmark. Public web reverse search,
OCR, automatic corporate group/alias reconciliation and broad first-party
website discovery still require further integration. No live search or
mailbox-provider credentials are provisioned by this change.


### Email intelligence completion wave (migration 0009)

- KW_COLLECTION_PARALLELISM=1–4 (default 2) enables bounded concurrent
  approved-source jobs on PostgreSQL, one publisher family per batch. SQLite
  remains serial. Temporary transport failures retain a durable exponential
  retry schedule; the worker does not sleep through outages.
- KW_PDF_OCR_ENABLED=1 enables local bounded OCR only on otherwise unreadable
  PDF pages (at most two pages per document). The image includes Poppler and
  English Tesseract. OCR-derived locators explicitly require review.
- KW_EMAIL_CANDIDATE_LIMIT=1–3 caps the private inference projection.
  KW_EMAIL_DNS_POLICY_SIGNALS=1 optionally adds SPF/DMARC presence signals,
  never a mailbox assertion.
- KW_REVERSE_EMAIL_SEARCH_APPROVAL is an optional JSON object containing
  search (the existing Approval object), permission_ref (separate reviewed
  permission to disclose published business addresses to the provider), and
  max_per_wake (1–10). The stage uses only accepted, current published work
  addresses for requested roles, never inferred addresses, private mailboxes,
  or ambiguous identities. It shares the provider/request budgets and does
  not retry an ambiguous submission. Reverse URL proposals still need
  independent source review before any collection. Migration 0009 binds
  those proposals to the original accepted claim and approval expiry.

The source-scoped identity reconciliation projection only groups reviewed
records agreeing on employer, normalized name, current title and professional
profile. It preserves all original graph IDs; conflicts remain unresolved.
The evaluator now requires explicit independent negative/adjudication labels
or an explicitly exhaustive truth set to count an incorrect candidate. Domain,
association, precision, coverage and false-positive metrics state their own
denominators; unavailable truth is not scored as a failure.

Reapply deploy/roles.sql after alembic upgrade head. Live reverse discovery,
OCR quality, broader corporate group/alias discovery, true cold-start live
acquisition and mailbox verification are not established by synthetic tests.


#### Corporate identity and typed evidence graph (migration 0010)

Use the isolated company_identity_discovery source field before the mail
domain is known. A separately reviewed corporate observation with explicit
matching registration and company name can establish website and alias
evidence. Name-only observations remain contextual. Parent/subsidiary
evidence never transfers mail-domain ownership. Canonical-domain conflicts
and HTTP redirect targets are recorded without following or trusting them.
Document evidence records the actual request, publisher category, extraction
method, publication date where available, hash and expiry.
The owner-only email-intelligence route accepts ?include_graph=true for a
typed view of canonical relational evidence and separately classified
read-time hypotheses. Historical employment requires explicit departure
evidence. No inferred address becomes a canonical observed fact.

Apply migration 0010_document_evidence and reapply deploy/roles.sql before
running the updated services. Independent live acquisition and benchmark
gates remain mandatory.


#### Scoped domains, narrative extraction and acquisition replay

Mail-domain evidence accepts the original string or an explicit object with
domain, business_unit, region, valid_from and valid_to. The private projection
shows current, stale, future and historical associations. Historical evidence
never authorizes candidate generation; conflicting retirement/current claims
require a later explicit start date. A scoped domain only applies to a
professional with matching reviewed employment context. No domain is inherited
from a parent or from an unrelated business unit. Pattern learning is
partitioned by exact reviewed unit/region (including unknown scope). This is
conservative: unlabelled scope is not silently assigned to a division.

Existing HTML/JSON-LD/PDF tools are reused. The narrative parser accepts
bounded explicit name/title/employer sentences and labelled contact records;
it does not borrow email addresses from other paragraphs. All findings remain
pending until reviewed. The scheduler now permits up to two identity sources,
two domain sources and three contact sources per account, subject to the
unchanged 200-job request and daily fetch ceilings. It checks prerequisites
between batches. Source and claim approvals remain mandatory; it does not
autonomously grant itself permission to collect data.

The private acquisition_experiments CLI runs baseline, full and nine
method-disabled variants through the actual collection worker on independent
SQLite copies. init ROOT MANIFEST COLD_SEED [--warm-seed WARM_SEED] [--exclude
DEVELOPMENT_MANIFEST] creates isolated copies. advance ROOT MODE VARIANT CORPUS
APPROVALS [--review-ids REVIEW_IDS] runs a bounded round against a hash-pinned
replay corpus. Review IDs must come from pending evidence within that variant.
freeze ROOT MODE VARIANT produces immutable predictions and hash receipt;
use email_evaluation to evaluate against separate truth. Cold seed allows
registry/qualification only; warm seed may contain approved prior evidence.
The graph-reuse ablation uses the cold seed. All replay source documents must
be hash-pinned, with exact approved URLs. Optional frozen search receipts use
query hashes and the existing permission/budget objects. No live DNS or
mailbox calls occur during replay. Domain-validation live ablation still
requires a controlled live run; replay is not live acquisition accuracy.
Source permissions, truth labels, and independently reviewed decisions must
be supplied privately, never committed to the repository.


#### Engineering completion extensions

- Explicit dated corporate email-domain migrations create separate pending
  predecessor/successor evidence; graph validity and published intervals
  intersect. Company-wide retirement also blocks scoped reuse unless an
  explicit later effective date restores the association.
- Approved source collection supports HTML, PDF/OCR, UTF-8 text, explicit
  CSV headers and bounded DOCX/PPTX Open XML text. No macro execution,
  external entity resolution, or embedded objects. No arbitrary legacy
  binary Office formats. All observations still require review.
- Owner source registration may use --defer-prerequisites. This stores an
  exact preapproval, not domain/identity ownership. The scheduler and
  collector revalidate real evidence before every fetch. Review and source
  authorization cannot be bypassed by autonomous scheduling.
- Acquisition experiments execute the baseline, full and all nine ablation
  variants independently. Optional dns_responses in the replay corpus use
  mx/null_mx/nxdomain/blocked/timeout/implicit_a/no_route fixture responses
  via the real DNS adapter. Fixture cache rows are not visible to production.
- The advance command also supports --live with a separate corpus config
  {"mode":"live_acquisition"}, KW_LIVE_ACQUISITION_EXPERIMENT_APPROVED=1
  and KW_CONTACT_PROCESSING_APPROVED=1. Standard provider credentials,
  budgets and source approvals still apply. Live and replay rounds cannot
  be mixed; external cost remains unknown until provider billing is
  independently reconciled. No live benchmarks are implied by fixture tests.


#### Complete frozen acquisition comparison

After all eleven variants are frozen, run
`python -m lead_engine.acquisition_experiments report ROOT TRUTH_JSON OUTPUT_JSON`.
The report verifies each prediction hash, all recorded round hashes, target
IDs, method switches, execution mode and identical frozen source protocol
before opening independent labels. It reports per-variant denominators,
baseline improvement and all nine marginal effects separately for cold and
warm cohorts. No incomplete matrix or mixed live/replay comparison is
accepted. The duration is worker-only; live cost remains unknown until a
measured provider ledger is available. The comparison never modifies the
benchmark graph or runs research against the truth labels.

See the [personal research pilot](docs/PERSONAL-RESEARCH.md) for role-based page ranking, public source discovery, employer biographies and optional local Reacher checks.


### Identity matching v2 (opt-in)

Use `--identity-v2` with `kw-find-contacts`, `kw-collect` or `kw-contact-recovery`. Repeat `--title` in priority order, or omit it to use the selected function’s default titles. The widest allowed match is controlled by `--title-match exact|equivalent|related`. A pinned ESCO label index is optional via `--title-taxonomy`.

```sh
kw-find-contacts 'Example Foods Ltd' example.org contacts.json --identity-v2 \
  --title 'Financial Controller' --method targeted --provider parallel --budget 3 \
  --pages employer.json --knowledge private-graph.sqlite
```

The example sends public company and job-title queries. For a local run, omit the provider and budget. Supply up to eight same-domain HTTPS snapshots in a JSON array, each with a `url` and one of `html`, `excerpt` or `pdf_base64`. KLI runs supplied PDF bytes through its document sandbox. Document URLs alone do not trigger downloads.

* **Ranking.** Exact titles precede equivalents and related titles. The main list holds up to three confirmed or probable people. Executives and operations are separate fallbacks unless requested. Weak or conflicting identities go to review or are withheld. The confidence label describes evidence agreement. Every result is pending. A name and role without a direct channel has `selection_basis=employer_mention`.
* **Identity.** A shared profile can reconcile compatible spelling, accents and middle initials. Namesakes, conflicting profiles and role disagreements cannot transfer contact details. KLI records dated mentions separately. It checks departures against later appointments and counts independent publishers once. The finder removes raw evidence excerpts from its report and cache. Keep offline diagnostic files private.
* **Employer.** Legal forms, Irish qualifiers, a leading “The” and a trailing “Company” do not change the employer. An upper-case initialism of three or more letters is an abbreviation, which stays low confidence. A group name such as “Example Foods Group” is withheld until reviewed. A foreign or regional entity such as “Example Foods UK” remains another employer. With `--company-id`, reviewed parents and subsidiaries go to the review list and never transfer employment. Reviewed alternative websites confirm names and roles but never supply email.
* **Person.** Honorifics and trailing professional credentials are removed before matching. Hyphenated names and a first initial match the full name. A dated current role takes precedence over an undated headline, but confidence is capped at medium. JSON-LD `Person` entries on employer pages are used when `worksFor` is absent or names the target.
* **Graph.** A configured company graph stores pending main and fallback candidates, including custom titles. Only active undated employer cards observed in the last 30 days and past departures inform v2 reconciliation. Predictions cannot corroborate themselves. A graph change or expiry changes the cache key.
* **Search.** Managed v2 picks unused batches within the selected method and budget. It prioritizes missing titles, employer confirmation through reviewed aliases, profile references, current employment through appointment announcements, corroboration or contact channels. Inspect `methodology.runs` for the dispatched queries, reasons and response hashes. No discovered person or address is added to a query. Provider comparisons use the same fixed order for all engines. Frozen replays preserve the historical batches and exclude graph feedback. A replay measures extraction and ranking, while live retrieval needs its own evaluation.

Replay the frozen batches with the same evidence and budget, then freeze before evaluation:

```sh
kw-contact-recovery INPUTS PAGES DISCOVERY MX OUT_ORIGINAL --revision SHA
kw-contact-recovery INPUTS PAGES DISCOVERY MX OUT_V2 --revision SHA --identity-v2 --title 'Financial Controller'
kw-extraction-diagnostics INPUTS DISCOVERY OUT_DIAG --revision SHA --title 'Financial Controller'
```

# GEMINI CODE FILE IS FOR EMAIL VERIFICATINO SCRIPT IN DOCKER
```sh
# Standard E2E run (reuses existing container if already up)
.\verify-reacher-e2e.ps1 -Email "kagan.timur.ds@gmail.com"

# Pull latest image, recreate container, and capture debug logs
.\verify-reacher-e2e.ps1 -Email "kagan.timur.ds@gmail.com" -Pull -Recreate -RustLog debug

# Tear down the local container
.\verify-reacher-e2e.ps1 -Clean
```

The diagnostics report counts the original parser's unparsed references, those with a recognised employer prefix, what v2 recovered or lost, and the role phrases still blocking extraction. A local 20-title check of quantized `sentence-transformers/all-MiniLM-L6-v2` (mean pooling and cosine similarity) ranked Assistant Financial Controller (0.808) above Financial Comptroller (0.800) for Financial Controller. KLI keeps explicit title and seniority rules. No embedding model is required.
