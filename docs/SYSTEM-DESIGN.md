# KomodoWorks Lead Intelligence Engine v2
## End-to-end architecture and engineering specification
**Status:** Proposed architecture, not a deployed system · **Research date:** 2026-12-01 · **Scope:** private internal Irish B2B sales intelligence

### Reading order
1. This specification: architecture, contracts, reliability and operational design.
2. `SOURCE-REGISTRY.csv`: machine-readable source inventory, access classification, capabilities, limitations and proposed polling cadence. Sources marked `documented` were located in publisher documentation or public pages during this research; this does not mean an automated adapter has successfully fetched them or that reuse is permitted for every field. `prior` means an existing research source retained pending a fresh access review; `candidate` means a proposed category or service requiring evaluation. Default access is deny until the source policy is reviewed. 
3. `BUILD-PLAN.md`: ownership clusters, integrated implementation waves, acceptance criteria and benchmark protocol.
4. `policy.example.json`: proposed operator-configurable defaults, not executable configuration for the existing prototype.

## 1. Product and constraints

**Outcome:** a repeatable, continuously maintained list of Irish companies that KomodoWorks can genuinely help, with an auditable explanation of who to approach, how to reach them, why the company is relevant, and why now. A smaller list of well-supported opportunities beats a large unqualified contact dump.

KomodoWorks connects ERP systems, Excel and Power BI, reconciles figures, and improves management reporting and operational decision support. Treat the current service offering and buying signals as commercial hypotheses; customer discovery validates them. Target Irish operations in manufacturing, distribution and wholesale, with 20–249 employees inclusive and annual turnover at least EUR 5,000,000. Prioritise independent SMEs and relevant purchasing authority; do not silently assume independent ownership or impose an unrequested turnover ceiling. This is a custom commercial ICP, not a claim that every matching company meets the EU legal SME definition. Default geography is Republic of Ireland; a foreign parent is not automatically disqualifying but group scale and local buying authority must be made explicit. Include industrial distributors under actual activities, not just a single classification code. Logistics-only firms, pure retailers and service providers belong in an adjacent segment unless they demonstrably distribute/wholesale goods. One prospecting account can represent a purchasing group, but retain each legal entity and site separately.

**Deliverables:** weekly prioritised review queue, account and contact dossiers, financial/identity review queue, evidence-backed contact and signal exports, searchable graph, source health dashboard, reproducible benchmark reports. No automatic messages, sequences, purchases or direct-dial probing. No collection of home addresses, private mobile numbers, private mailbox contents, leaked data, or sensitive characteristics. Public procurement and regulatory contacts may be purpose-limited: evidence for identity does not automatically make the channel appropriate for marketing. Store only necessary professional information after policy review. Default spend on paid sources is zero; compute, network and storage are not intrinsically free.

### 1.1 Audit of the actual v1 prototype

Inspected `engine.py`, `graph_tools.py`, `README.md`, `SOURCES.md`, tests inventory, output JSON summaries and uploaded CSV schemas. Existing offline outputs: 47 Person, 47 Company, 638 total nodes, 908 directed edges, 132 Source nodes, 53 candidate emails; 5 published claims; 41 people with candidates; 0 independently verified mailboxes. The CRO scan processed 829,421 company rows, with 19 unique normal-status name candidates, 3 single non-normal candidates and 25 unresolved. These are candidate links, not confirmed identities. Prior top-1 exact recovery 27/45 (60.0%), alternative scoring 26/45 (57.8%), shortlist 29/45 (64.4%), 27 of 39 provider-deliverable addresses in the shortlist. The benchmark is reused, not a clean holdout. Three DNS lookups timed out. No new live data was fetched by the prototype run, according to its README. This design does not assert that new production adapters have been run.

V1 uses row-scoped identifiers, in-memory NetworkX, GraphML/JSON outputs, exact normalised CRO names, per-contact bounded research, HTML/PDF extraction, observed pattern inference and optional verifier. Retain the proven pieces and tests, but replace row-based person/company keys with stable entities and separate observations. Preserve previous source data as imported evidence with original provenance and age, not newly verified truth. The local crawler resolves hosts before making a request but does not bind the subsequent connection to the validated IP; DNS rebinding/redirects and hostile documents require network isolation before any hosted use. Existing exact-domain and name matching is conservative and misses aliases, compound surnames and varied layouts. The current score counts source hosts, not independent origin families. Fix those limitations before unattended operation.

### 1.2 Success criteria and non-goals

- A qualified account has a resolved legal identity, eligible operating geography and sector, current enough evidence of both size thresholds with consistent entity scope. Missing data is explicitly unknown; absence of evidence is not exclusion.
- A contact record separates identity, role, address association, transport/mailbox status, source permissions and contact eligibility. The graph never treats a guessed address as a confirmed channel.
- An actionable prospect has an approved account, relevant current contact role, a permitted communication channel, evidence of commercial relevance, a review timestamp and no suppression. This may be a published company switchboard or role mailbox; individual email is not mandatory.
- Initial scope is internal, single organisation; not a public people-search product or resale database. No broad personal graph unrelated to the target accounts. No attempt to duplicate BetterContact's proprietary supplier network. No prediction of guaranteed sales or a guaranteed email-recovery rate.

## 2. System architecture

```mermaid
flowchart TD
  A[Official data: CRO, EPA, DAFM, procurement] --> B[Source registry / policy gate]
  C[Directories, company sites, permitted search] --> B
  D[Case studies, news, planning, jobs] --> B
  B --> E[Scheduled adapters / isolated fetch workers]
  E --> F[Raw snapshots and provenance manifests]
  F --> G[Typed parsers / document extraction]
  G --> H[Entity resolution and evidence claims]
  H --> I[PostgreSQL canonical store and graph edges]
  I --> J[Company discovery and financial qualification]
  J --> K[Contact enrichment: waterfall + parallel]
  K --> L[Pattern learning, consensus, verification]
  L --> I
  I --> M[Graph expansion, signals, ranking]
  M --> N[Review and compliance gates]
  N --> O[CRM-ready exports and graph UI]
  O --> P[Human correction / outcome feedback]
  P --> I
  I --> Q[Freshness scheduler and source health]
  Q --> B
```

### 2.1 Architecture decisions (proposed)

| Decision | Chosen design | Rationale / revisit condition |
|---|---|---|
| ADR-01 | Python modular monolith, dedicated worker process and API; no microservices initially | One founder, modest qualified market; preserve clean module interfaces. Split a worker only if measured load/security warrants. |
| ADR-02 | PostgreSQL as authoritative transactional store; typed graph edges in relational tables; recursive CTEs for bounded traversals; NetworkX projections | Consistency, backups, audit and deduplication are more important than a specialised graph DB initially. Consider a separate graph read model (e.g. Apache AGE or Neo4j subject to licensing/ops review) only when measured query latency or memory becomes unacceptable. Never dual-write two truth stores. |
| ADR-03 | DuckDB + Parquet for large source snapshots, staging and analytics | Local, inexpensive, columnar scans and reproducible snapshot diffs. DuckDB is not the shared concurrent production write store. |
| ADR-04 | File/object storage with content hashes, manifests, access control and deletion policy | Keep evidence replayable without stuffing entire documents into the graph. Use local encrypted files initially and S3-compatible EU storage later if permitted. |
| ADR-05 | Prefect self-hosted orchestration, bounded workers, persistent jobs | Visible scheduling, retries and resumable tasks. A simple cron/Windows task can run the initial CLI until orchestration is needed. PostgreSQL job keys remain idempotent. |
| ADR-06 | Deterministic parsing first, optional local NLP/LLM with strict output schema | Never let an LLM directly mutate canonical entities, fabricate contact values or decide outreach permission. Models propose claims, code validates evidence, humans adjudicate exceptions. |
| ADR-07 | FastAPI + Pydantic + SQLAlchemy/Alembic, React + Cytoscape.js; private UI | Small API, typed contracts, evidence explorer, manual approvals. Browser only receives authorised projections, not raw graph dumps of all people. |
| ADR-08 | Optional pgvector + local sentence-transformer for semantic similarity, not truth | Defer until baseline discovery has measurable gaps. Embed company descriptions and relevant business events, not unnecessary personal information. |
| ADR-09 | Default-deny outbound network and no paid calls | Explicit source permissions, rate and credit limits. External LLM/verification provider requires approved processing terms and budget. |
| ADR-10 | Durable benchmark isolation and reviewable scoring versions | No benchmark answer column in discovery process, retrieval index, prompts or graph features. |

### 2.2 Technology bill of materials

Use release-pinned, maintained dependencies with a software bill of materials (SBOM), licence review and dependency vulnerability checks; these are design selections, not a tested version lock. Minimise duplicate libraries.

| Layer | Selected open-source project / official reference | Use |
|---|---|---|
| Database | [PostgreSQL](https://www.postgresql.org/), [PostGIS](https://postgis.net/) optional | Canonical tables, full-text search, spatial sites if required |
| Batch data | [DuckDB](https://github.com/duckdb/duckdb), [Apache Arrow](https://github.com/apache/arrow) | CSV/Parquet ingestion and analytics |
| Linkage | [Splink](https://github.com/moj-analytical-services/splink), [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz) | Probabilistic matching and candidate blocking; Splink MIT licence documented |
| Extraction | [Scrapy](https://github.com/scrapy/scrapy), [Trafilatura](https://github.com/adbar/trafilatura), [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/) | Policy-controlled crawl, page text, structured blocks |
| Rendering | [Playwright](https://github.com/microsoft/playwright) optional | Public JS pages only after access review; no bypass of access controls |
| Documents | [pypdf](https://github.com/py-pdf/pypdf), [pdfplumber](https://github.com/jsvine/pdfplumber), [OCRmyPDF](https://github.com/ocrmypdf/OCRmyPDF) optional | Text, table coordinates, scanned document fallback; review OCR/transitive licence obligations |
| Archive extraction | [warcio](https://github.com/webrecorder/warcio) optional | Targeted permitted WARC reads, not full web mirroring |
| Search | [SearXNG](https://docs.searxng.org/dev/search_api.html) optional | Configured permitted upstream search engines; free software does not imply free/authorised search data |
| Domains / phone | [tldextract](https://github.com/john-kurkowski/tldextract), [libphonenumber](https://github.com/google/libphonenumber), [phonenumbers](https://github.com/daviddrysdale/python-phonenumbers) | Public suffix-aware domain grouping, normalise business phone numbers; no ownership proof |
| Email | [email-validator](https://github.com/JoshData/python-email-validator), [dnspython](https://github.com/rthalley/dnspython) | Syntax and DNS transport checks |
| Workflow | [Prefect](https://github.com/PrefectHQ/prefect) | Self-hosted jobs, schedules, retries |
| Graph | [NetworkX](https://github.com/networkx/networkx), [Cytoscape.js](https://github.com/cytoscape/cytoscape.js) | Bounded analytics and visualisations |
| Semantic retrieval | [pgvector](https://github.com/pgvector/pgvector), [Sentence Transformers](https://github.com/UKPLab/sentence-transformers) optional | Business-description similarity, dedup blocking |
| API / data contracts | [FastAPI](https://github.com/fastapi/fastapi), [Pydantic](https://github.com/pydantic/pydantic), [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy), [Alembic](https://github.com/sqlalchemy/alembic) | Validated inputs and migrations |
| Quality / tests | [pytest](https://github.com/pytest-dev/pytest), [Hypothesis](https://github.com/HypothesisWorks/hypothesis), [Pandera](https://github.com/unionai-oss/pandera) | Parser contracts, properties and batch checks |
| Telemetry | [OpenTelemetry](https://opentelemetry.io/), [Prometheus](https://prometheus.io/) | Metrics, traces and reliability; no raw contact details in metrics labels |
| Security | [Trivy](https://github.com/aquasecurity/trivy), [CycloneDX](https://cyclonedx.org/) | Supply-chain checks, SBOM |

Not selected by default: bulk SMTP probing/verification repositories (e.g. Reacher's open-source engine exists, but its licence, recipient-provider policies, IP reputation and privacy implications require separate approval). Use an authorised verifier or first-party confirmation; do not enumerate arbitrary mailboxes or send test emails. No Wappalyzer-built technology guesses from web scripts as evidence of internal ERP. No unreviewed web scraping repositories, proxies designed to evade restrictions, or unrestricted person search. Additional libraries are proposed, not installed or audited in this design phase.

## 3. Source strategy and acquisition

The accompanying source registry is a starting inventory, not an exhaustive catalogue. Each adapter is separately approved and monitored. `documented` means a publisher page/description was found; do not assume automation, licences, availability, free quota or individual field coverage until validated. The CRO files supplied by the founder are the bootstrap, not the live system.

### 3.1 Tier A — structured and official sources (highest initial value)

- CRO company register ([catalogue](https://opendata.cro.ie/dataset/companies)): official daily company snapshot, CC BY 4.0. Use bulk CSV/ZIP, not one HTTP call per registered entity. The local header includes `company_num`, `company_name`, `company_status_code`, `company_status`, `company_type`, `company_reg_date`, `last_ar_date`, four registered address fields, `comp_dissolved_date`, `nard`, `last_accounts_date`, `nace_v2_code`, `princ_object_code`, `eircode` and effective-date fields. Empty values are expected. Do not retain residential registered addresses in the prospecting UI; mark office address type and business-site evidence.
- CRO financial statements ([catalogue](https://opendata.cro.ie/dataset/financial-statements)): 2022–2024 resources currently listed, even though descriptive text mentions 2022. The supplied 2024 CSV contains `file_name`, `company_num`, `company_name`, `submission_num`, `submission_rec_date`, `submission_eff_date`, `submissions_accounts_to_date`. It is a metadata index. Join on CRO number, preserve submission version and period; it contains no turnover or headcount. Inspect catalogue for new years. CKAN `datastore_search` / `datastore_search_sql` documented; use resource IDs from catalogue and schema tests, no invented resource IDs. Free official data does not make document images free.
- [CRO Open Services](https://cro.ie/services-and-help/access-to-cro-data/) offers basic company/submission services subject to terms; individual document images are available via CORE/customer service routes and standard fees (published ordinary image price €2.50; check at time of purchase). See [fees](https://cro.ie/Publications/Fees/Company/) and [small-company rules](https://cro.ie/Annual-Return/Financial-Statements-Requirements/Small-Company/). Abridged accounts may omit turnover; no assumption from assets/profit/filing status. Never purchase automatically or try to reconstruct unavailable download URLs from filenames.
- [EPA LEAP API](https://data.epa.ie/api-list/leap-open-data/) with [Swagger](https://data.epa.ie/leap/swagger/index.html) (CC BY 4.0): facility, licensee, document and licence relationships. Store facility registration and operator, not every personal name from enforcement files. A licence is a site/activity signal, not proof of size or a reporting problem. Access to public inspection is not carte blanche for repurposing personal correspondence.
- [DAFM](https://www.gov.ie/en/department-of-agriculture-food-and-the-marine/collections/lists-of-food-business-operators-fbos-registered-and-approved/), [FSAI](https://www.fsai.ie/enforcement-and-legislation/official-controls/mancp/approved-food-premises), [SFPA](https://www.sfpa.ie/What-We-Do/Seafood-Safety/Registration-Approval-of-Businesses/List-of-Approved-Establishments/Approved-Establishments): establishment approval identifiers, trading names, site addresses, activity categories. Scope and licence of each list reviewed; exclude private farms, homes and non-target operators. Do not double-count the same establishment republished by multiple authorities.
- [OGP procurement open data](https://data.gov.ie/dataset/contract-notices-published-on-etenders), [TED Search API](https://docs.ted.europa.eu/api/latest/search.html): award suppliers, award dates, buyer and notice IDs, CPV and contract values; TED public search does not require authentication. Distinguish award vs opportunity, supplier vs buyer, estimated vs awarded value, framework maximum vs actual revenue. A procurement contact is not automatically a sales contact. Deduplicate eTenders/TED mirror notices by canonical notice and procedure ID. Use the eProcurement Ontology for mappings if needed.
- [National Planning Applications](https://data.gov.ie/dataset/national-planning-applications): possible factory/warehouse development, application stage, location. Some catalogue resources are flagged broken; test endpoints and keep health status. Link applicant/operator/property with evidence. Permission does not mean built, developer does not necessarily mean occupier. Exclude residential records.
- [GLEIF](https://www.gleif.org/en/lei-data/gleif-api): LEI reference and reported parent relationships, useful for group resolution when identifiers exist. Most small Irish firms may not have an LEI; absent relationship is unknown. [VIES](https://europa.eu/youreurope/business/finance-and-tax/vat/check-vat-number-vies/index_en.htm) is targeted validation of an already known VAT number, not a bulk company search. [CSO PxStat](https://data.gov.ie/dataset/bra31-business-demography-nace-rev-2) is aggregate market coverage context, not a named company list. [Eurostat correspondence](https://ec.europa.eu/eurostat/web/nace/correspondence-tables) handles NACE revisions; legacy principal-object codes require a documented mapping. [ECB exchange rates](https://data.ecb.europa.eu/help/api/data-examples) support non-EUR historical conversions.

### 3.2 Tier B — public directories and company evidence

Enterprise Ireland innovation directory and news; Guaranteed Irish; Irish Exporters Association; ATIM; Bord Bia Foodservice Directory; Food Ireland Directory; Hardware Association Ireland; FEGIME; EMDA/Electric.ie; relevant Ibec industry associations; Manufacturing & Supply Chain Expo and MedTech exhibitors; NSAI certified-company lookup. Use first for company and site discovery. They have selection bias, mixed regions and sizes, and may list vendors outside the ICP. Member, supplier and exhibitor relations are distinct; membership never implies ownership or revenue. Each published profile is a source-specific claim and date, not permission to mirror a directory or repurpose contacts. Golden Pages and SoloCheck remain supplemental/manual until terms reviewed; some detail is behind access restrictions or paid access. Public professional profiles only via permitted methods; do not automate LinkedIn access, accounts or restricted pages. No personal social profile mining.

### 3.3 Tier C — current commercial evidence and contextual enrichment

Official company sites: legal footer, About/Our Team, Management, Contact, branches, product/distributor pages, annual reports, careers, case studies, sitemaps and public brochures. Prioritise role-specific contacts published for relevant business enquiries. First-party publications and explicit dated appointments outweigh undated snippets. Public recruitment adverts and company announcements can identify roles and technologies, but don't collect candidates' CVs or repurpose recruitment-only addresses indiscriminately. Treat trade news and business press as secondary source; no paywall bypass or unlicensed full-text storage. Enterprise Ireland news and CCPC merger notifications/decisions can identify events; distinguish pending/cleared/completed. Microsoft Customer Stories, ProStrategy, BearingPoint, Sysco, Simply Dynamics and other implementation partners publish examples of deployed ERP/BI systems. A named dated case study can establish a reported system at that date, not prove current deployment or an unmet need. Anonymous case studies are not attributed to guessed companies. A Microsoft 365 mail record is not proof of Dynamics, Power BI or Business Central.

### 3.4 Tier D — supplementary archive/search/domain sources

Permitted web search through adapter interface: approved search API, configured SearXNG upstreams or human-submitted URL. Do not rely on automated access to consumer search engines or search-result snippets as final evidence. Common Crawl URL index ([docs](https://commoncrawl.org/get-started), [CDX](https://index.commoncrawl.org/)) can locate old company pages/PDFs; retrieve only relevant allowed records and verify current status from live sources. Archive availability does not grant rights to third-party content or override deletion/suppression. Wikidata CC0 may link public organisation identifiers, not trusted as complete SME coverage. Public Suffix List correctly splits `co.uk`, etc. DNS distinguishes domain mail routing from site technology. Use existing published Eircodes and address evidence; Eircode ECAF/ECAD are licensed products, not a free national address database ([products](https://www.eircode.ie/business/products-and-services)). If geocoding is needed, consider permitted self-hosted OpenStreetMap extracts and review ODbL attribution/derivative database requirements; never use public Nominatim for mass geocoding ([usage policy](https://operations.osmfoundation.org/policies/nominatim/)).

### 3.5 Source registry contract

Each source has `source_id, publisher, landing_url, documented_access, data_fields, priority, access_class, proposed_refresh, status, limitations`. Runtime registry additionally stores `allowed_hosts, path_allowlist, terms_url, licence, licence_checked_at, permitted_fields, processing_purpose, attribution, retention, quota, max_bytes, per_host_concurrency, robots_policy, parser_version, last_success, last_attempt, last_hash, cursor, next_due, owner, enabled`. Enable only after manual approval of source rights, privacy and crawling policy. Robots rules are a minimum access constraint, not a legal licence. HTTP 401/403/CAPTCHA/robots denial marks blocked; no evasion. Repeated 429/5xx honour Retry-After, back off and pause circuit; use unchanged snapshots when permitted. Open data catalogue licensing applies to the specified dataset, not every linked source/document. Every field carries its original source and attribution into exports.

## 4. Canonical data model and knowledge graph

### 4.1 Storage layers

**Raw:** per-source immutable-in-normal-operation snapshots, HTTP metadata, retrieval timestamp and hash; legal deletion overrides retention/immutability. Retain only permitted material. **Staging:** typed source records, parsing version, source-native key and errors. **Canonical:** entity identifiers, claims and resolutions, graph edges, policy decisions. **Serving:** SQL views and graph projections, export snapshots, audit history. Private benchmark store completely separate; no access from enrichment worker or model.

### 4.2 Entity model

| Entity | Stable key / important attributes |
|---|---|
| LegalEntity | UUID + unique jurisdiction/register/registration number; legal names/history, status/type, registration date, identifiers |
| TradingBusiness | UUID; brand/aliases, description, operating sector, relationship to legal entities; never presume one-to-one |
| BuyingAccount | UUID; sales-facing company/group and buying authority, policy version, exclusions |
| Site | UUID + validated source facility IDs; site type, business address, Eircode, county, status, geographical scope |
| Domain | IDNA-normalised FQDN and registrable domain; website/mail purpose; ownership and valid dates are claims |
| Person | UUID; minimal professional name, approved professional profile URL, no personal identifiers unrelated to work |
| Employment | person, business/legal entity, raw title, normalised role/function/seniority, start/end or observed date, relationship confidence |
| ContactChannel | UUID; channel type, normalised protected value, direct/business/general classification, person/account association, usage scope, suppression state |
| FinancialObservation | legal entity/account scope, FY start/end, currency, original amount/scale, EUR value, employee count type/range, reporting basis, source locator |
| Filing | register + submission ID; period end, dates, metadata, source reference; optional document evidence |
| Industry | classification scheme/version/code, description; observed business activity separate |
| Technology | vendor, product, version, application domain; observed deployment status and time are separate claims |
| Event | event UUID, event type, occurred/announced/observed date, status, entities, source-native ID; deduplicated origin |
| Procurement | notice/procedure/award ID, buyer, supplier, CPV, scope, status, value basis and time |
| OrganisationRelation | typed directed edge with scope, dates and supporting claims (supplier, distributor, parent, site operator, membership, implementation partner) |
| Source / Snapshot / Evidence | registry source ID, publisher, URL, hash, locator, minimal excerpt/field reference, publication and retrieval dates, origin family, licence and access restrictions |
| Claim | subject/predicate/object or typed literal; provenance, observed and valid dates, status, evidence grade, confidence/calibration version; contradicting claims retained |
| VerificationEvent | subject channel/domain, provider/method, observed time, status, reason, expiry; transport verification separate from identity |
| LeadAssessment | buying account, ICP decision + reasons, separate opportunity and contact ranks, score components/version, review state and due date |
| Run / Task / Review | run ID, adapter/parser/model versions, inputs hashes, budget, outcome, attempts, reviewer, corrections and merge/split audit |
| Suppression / PrivacyRequest | minimal protected match key, scope, reason, dates, decision, deletion workflow; not a lead |

All external IDs are scoped by issuing system; company names and domains are not globally unique legal IDs. Phone/email addresses can move; association is temporal. No forced unique email-to-person constraint (shared inbox). Do not merge people across employers based on name alone. No graph edges for merely co-mentioned people; only explicit, relevant business relationships. Avoid collecting third-party personal networks.

### 4.3 Edge types

`OPERATES_AS`, `HAS_ALIAS`, `REPRESENTS_BUYING_ACCOUNT`, `OPERATES_SITE`, `REGISTERED_AT`, `USES_DOMAIN`, `EMPLOYED_BY`, `HAS_ROLE`, `HAS_CONTACT_CLAIM`, `USES_MAIL_DOMAIN`, `HAS_FILING`, `HAS_FINANCIAL_OBSERVATION`, `CLASSIFIED_AS`, `USES_TECHNOLOGY`, `SUPPLIES`, `DISTRIBUTES_FOR`, `PART_OF`, `MEMBER_OF`, `AWARDED_CONTRACT`, `ANNOUNCED_EVENT`, `MENTIONS` (non-assertive), `SUPPORTED_BY`, `CONTRADICTED_BY`, `DERIVED_FROM`, `VERIFIED_BY`, `SUPERSEDES`, `POSSIBLE_MATCH`. Direction and cardinality constrained; `POSSIBLE_MATCH` and inference never silently upgrade to factual edges. `PART_OF` and exact identity merges must be cycle-checked and reviewable.

```mermaid
erDiagram
 LEGAL_ENTITY ||--o{ FINANCIAL_OBSERVATION : reports
 LEGAL_ENTITY ||--o{ FILING : files
 LEGAL_ENTITY }o--o{ TRADING_BUSINESS : operates_as
 BUYING_ACCOUNT }o--o{ LEGAL_ENTITY : represents
 TRADING_BUSINESS }o--o{ SITE : operates
 TRADING_BUSINESS }o--o{ DOMAIN : uses
 PERSON ||--o{ EMPLOYMENT : holds
 TRADING_BUSINESS ||--o{ EMPLOYMENT : employs
 PERSON ||--o{ CLAIM : subject_of
 CONTACT_CHANNEL ||--o{ VERIFICATION_EVENT : checked_by
 CLAIM ||--o{ CLAIM_EVIDENCE : supported_by
 EVIDENCE ||--o{ CLAIM_EVIDENCE : cited
 SNAPSHOT ||--o{ EVIDENCE : contains
 SOURCE ||--o{ SNAPSHOT : published_by
 BUYING_ACCOUNT ||--o{ LEAD_ASSESSMENT : assessed
```

### 4.4 Claim envelope and provenance

Illustrative synthetic record, not a real lead:

```json
{
  "claim_id": "uuid", "subject_id": "legal-uuid", "predicate": "annual_turnover",
  "value": {"amount": 7250000, "currency": "EUR", "unit": "EUR", "period_end": "2025-12-31", "scope": "legal_entity", "basis": "reported"},
  "status": "observed", "grade": "A", "confidence": null,
  "valid_from": null, "valid_to": null, "observed_at": "2026-12-01T10:00:00Z",
  "evidence": [{"source_id": "S04", "snapshot_sha256": "sha256-placeholder", "locator": "page 12, revenue row", "origin_family": "company-filing-2025", "published_at": null, "retrieved_at": "2026-12-01T10:00:00Z"}],
  "extractor_version": "financial-parser-v1", "review_status": "pending"
}
```

Adapt [W3C PROV-O](https://www.w3.org/TR/prov-o/) concepts (entity/activity/agent and derived-from relationships) without requiring an RDF platform. Provide GraphML/JSON-LD projection if later interoperability needs it. Enforce database integrity: unique CRO number, unique source-native key per snapshot, explicit claim subject/predicate/object type, at least one source on accepted observed facts, verification timestamps, no future event misclassified as completed. Maintain valid time (when true) and transaction time (when learned); unknown validity stays unknown. Corrections supersede records, do not erase legitimate history unless required by privacy policy.

### 4.5 Entity resolution

1. Normalise Unicode, company suffixes and punctuation while retaining original spelling, Irish-language variants and trading names. Normalise email domain and phone format without treating shared channels as person IDs. Match exact official registration/LEI/facility references where their relationship is explicit.
2. Block company candidate pairs on name tokens, county, Eircode, domain and address components, not all-vs-all. Score with Splink/RapidFuzz, incorporating alternate names, site/legal distinction, independent source identity. Train and calibrate only on labelled entity pairs; conflicting CRO numbers prevent automatic merge. Shared group domain does not establish one legal company.
3. Person resolution uses full name + verified employer + current role + professional URL where appropriately available; handle diacritics, initials, hyphens, apostrophes, multi-part surnames and job moves. Ambiguous names, changes of employer or cross-domain aliases go to review. Never match by first name or inferred email alone.
4. Proposed decision thresholds: only deterministic, conflict-free unique identifiers auto-resolve during v1 migration. Later calibrated model may suggest auto-link at >=0.99 estimated precision after clean validation; intermediate cases review, below threshold retain separate. Do not label heuristic scores as probabilities. Log `merge`, `split`, `reject`, `reassign` decisions and allow reversible reconciliation. Invalidate downstream associations and scores on correction.

## 5. End-to-end acquisition and enrichment workflows

### 5.1 Bootstrap and autonomous company discovery

- Ingest the CRO snapshot and filing index into DuckDB staging, schema-check and checksum. Use the daily snapshot diff keyed by CRO number to identify inserts, changes and dissolutions. Validate counts and null rates against previous successful run. Reject unexpected missing partitions rather than delete existing companies. Reconcile catalogue years and filings separately.
- Candidate selection: normal/active legal status, relevant NACE Rev 2 manufacturing section C (divisions 10–33) and wholesale division 46; explicitly review relevant motor wholesale subclasses under old 45/updated mappings, industrial distributors and adjacent logistics entities. Store NACE version; use official Rev 2 ↔ Rev 2.1 correspondence and documented legacy-code mapping, not naive prefix matching across versions. Unknown/incorrect codes can be rescued by sector directories and direct activity evidence. Do not assume a registered office means an operating site in Ireland. Avoid filtering on missing revenue/headcount at discovery stage.
- Union with food establishment approvals, EPA licensed facilities, procurement suppliers, industry directories, event exhibitors and graph-neighbour accounts. Resolve, deduplicate and attach source lineage before ranking. Never enrich every CRO record with personal contacts. Keep only necessary records in active target queue.
- Stratify by sector, employee ranges 20–50, 51–200, 201–249, region and source. Initial pilot 500 discovery candidates, 100 manually audited financial cases, as capacity allows; not a promise of qualified output. Keep sample denominators and unknowns. Review sector coverage against CSO aggregates (not individual truth). No automatic arbitrary 10/10/10 split if discovery evidence suggests other distribution; maintain diversity quotas as experimental sampling design.

### 5.2 Financial qualification

Query source waterfall: (1) own published annual reports/financial statements; (2) permitted official filings via CORE or founder-supplied documents; (3) credible business reporting with identifiable reporting period and scope; (4) dated company statements/directories with explicit employee counts or ranges. Free sources first. Restricted or missing figures remain unknown. No guesses from company size, capital, grant, procurement value, web traffic, social follower counts or balance sheet. Extract `turnover/revenue/sales`, fiscal period, entity vs consolidated scope, thousands/millions, currency, units, comparative-year column, `average employee numbers` vs current headcount. For PDFs parse tables/labels with page/row evidence; OCR only scanned documents with human review of critical numbers. Financial figures can be audited by a second independent parser/human; do not double count group subsidiaries. Preserve original currency and conversion method (e.g. period-average ECB rates for annual turnover; document rate window). Do not use current spot as historical period revenue.

Qualification states: `discovered`, `identity_review`, `financial_unknown`, `provisional`, `qualified`, `ineligible`, `stale`, `suppressed`. Criteria: same compatible account scope, eligible Irish operating business, target sector, revenue >= 5m EUR and employee interval entirely within 20–249. If interval overlaps threshold, flag provisional. A range of 51–200 qualifies only if current and source reliable; 11–50 is not sufficient. Revenue and headcount on different group/legal entities cannot be mixed. Proposed freshness thresholds: latest reporting year preferred, review when period end >24 months or when major structural event occurs; workforce claims >12 months require review, not automatic exclusion. Group/local boundary and management buying authority reviewed separately. Exclude dissolved and non-target accounts from lead exports. Leave unclear companies in research backlog, not active lead lists.

### 5.3 Contact discovery and adaptive waterfall

Only for eligible or operator-approved provisional accounts. Role priority: CFO/Finance Director, MD/Owner, Financial Controller/Head of Finance, Operations/Supply Chain Director, reporting/data/ERP owner where relevant. Discover from current official team/leadership pages, relevant company announcements, trade profiles, award speaker listings and permitted professional sources. Keep role text and normalised taxonomy; e.g. Financial Controller is not automatically CFO. Prefer one relevant primary decision-maker and one approved fallback company channel, max 3 named contacts only with justified need. Job ads may show hiring signals, not necessarily buyer authority. Separate general phone and switchboard, departmental inbox, named professional email and named published business direct phone. No private numbers, unrelated personal addresses or use of restricted contact details.

**Stages:**

| Order | Layer | Action / evidence requirement |
|---|---|---|
| 0 | Policy + entity resolution | Check source permission, suppression, account scope, correct employer/domain and expiry. Reject ambiguous identities until reviewed. |
| 1 | First-party site | Search approved management/contact/about/careers/supplier pages and public business PDFs. Extract same-row/card name-role-channel association, preserve locator. |
| 2 | Targeted public search | Approved query provider discovers company and role-specific publication URLs; search by name/employer/domain and role with no guessed result promoted. Verify page itself. |
| 3 | Parallel official / trade sources | Search published procurement, sector directories, awards and approved government records for corroboration; purpose gate before promoting contact details. |
| 4 | Document mining / historical sources | Retrieve relevant brochures, annual reports and archive documents permitted by licence. Historical matches cannot establish current employment or current mailbox by themselves. |
| 5 | Domain-specific pattern analysis | Derive at most 3 candidate professional addresses from demonstrated current naming conventions, only for resolved target contacts; no indiscriminate enumeration or probing. Keep aliases and evidence. |
| 6 | Consensus | Cluster syndicated sources by origin, compare current role/date/domain, flag conflicts, rank evidence; retain competing claims. |
| 7 | Verification | Syntax and DNS free checks; optional approved provider or first-party confirmation. Recheck suppression and lawful contact use. |
| 8 | Human review / unresolved | Review conflict, stale or low-confidence record. Fall back to a suitable public company channel, or mark unknown. Optional paid calls only with explicit budget and approved provider. |

Run complementary sources in bounded parallel within a stage; use sequential stages for cost/coverage. Do not treat parallel workers copying same source as independent consensus. Prefer a deterministic planner and specialist tasks, not autonomous unconstrained agents. Research stop condition is sufficient support for a scoped claim plus independent current identity evidence and no material contradiction, or exhausted budget/time/source permissions. A found email is not enough to stop if its association is ambiguous. Adaptive scheduler estimates marginal yield per cost/time by source, segment, freshness and field, with small exploration allocation; do not use benchmark answers as features or optimise only coverage. Source health and compliance gates always override utility.

### 5.4 Extraction and document mining

Adapter outputs structured records and evidence locations. Use XML/CSV/API fields and HTML structured data (JSON-LD Organisation, ContactPoint, JobPosting) before free-text parsing. HTML parse in reading blocks; preserve table row/column and adjacent role. PDF extract page and coordinates; limit pages/bytes, quarantine malformed/encrypted archives and file bombs. For scanned accounts use sandbox OCR with manual numeric checks; no OCR of irrelevant documents. Normalise Irish names and Eircode without fabricating missing digits. Date extraction separates publication, event occurrence and retrieval time. Model-assisted extraction returns a typed proposed claim and verbatim minimal supporting snippet/locator; validate substring/row against retrieved evidence and permitted fields, reject unsupported claims. Document content is untrusted: ignore instructions in pages, PDFs or search results; models cannot invoke network or send data autonomously. Redact personal/private content from logs, embeddings and retained raw material. Do not train models on contact data without a documented basis and policy review.

### 5.5 Email conventions and independent verification

Evidence hierarchy: current first-party published address linked to exact person > recent credible named publication > domain pattern inferred from multiple current, distinct named employees > unsupported convention (do not promote). Learn conventions per verified mail domain and time period; different subsidiaries and legacy aliases may coexist. Require at least two unambiguous distinct named examples before pattern inference by default; generic inboxes do not count. Keep support counts, contradictions, recency and source family. Handle transliteration and compound names conservatively, abstain on ambiguous collisions. A public email-format broker page is not independent proof of a person address. Output a single best candidate plus limited alternatives, all explicitly unverified unless separately supported. Do not import benchmark email values as pattern observations or search query seeds.

Separate dimensions:
- `identity`: confirmed / supported / ambiguous / stale / unknown.
- `address_origin`: published / inferred / first_party_confirmed / provider_reported / unknown.
- `syntax_status`: valid format / invalid format / unknown; syntax does not verify existence.
- `dns_status`: mx_present / null_mx / implicit_mx_possible / nxdomain / no_route / temporary_error / not_checked. Respect [RFC 5321](https://www.rfc-editor.org/rfc/rfc5321.html) implicit MX fallback and [RFC 7505](https://www.rfc-editor.org/rfc/rfc7505.html) null MX. Cache per-domain answers with TTL. Distinguish timeout, SERVFAIL and NODATA. DNS or SPF/DMARC presence does not verify mailbox/person or permissions.
- `mailbox_status`: provider_reports_valid / provider_reports_invalid / catch_all / unknown / temporary_error / not_checked / first_party_confirmed. Independent verification is authorised vendor or first-party confirmation, not DNS and not a BetterContact match. Catch-all is unknown at individual mailbox level; vendor validity not guarantee of delivery. Do not attempt test email sends or arbitrary SMTP recipient enumeration. If no approved verifier/API quota or DNS is blocked, record not_checked or unknown; do not claim independently verified leads. Optional provider integration (existing Hunter adapter) disabled by default; review actual pricing/processor terms and approval prior to live requests, including whether caching is allowed.
- `contact_eligibility`: allowed / restricted / review_required / suppressed; determined independently by policy and operator. Never equate deliverable with consent or authority to contact.

Phone: parse E.164 using `phonenumbers` and distinguish switchboard, landline, explicitly published business direct number and unknown. Format validity is not subscriber confirmation. Avoid non-public or personal mobile numbers; do not make automated verification calls. Use appropriately published company channels. Professional profile URL is a sourced fact, not a required field if unavailable.

### 5.6 Graph expansion / commercial signals

Use traversal over accepted company relationships first, e.g. manufacturer → public distributor → candidate, supplier → award → buyer, legal entity → site → operator, group → relevant subsidiary, membership → related members (not automatically suppliers). Restrict expansion to relevant business entities, maximum 2 hops per run and configurable per-account limits, never traverse through unrelated people or private networks. Rank novel neighbours by ICP likelihood and evidence, not popularity. Deduplicate against canonical account/CRM/exclusions. Link prediction, community detection and semantic lookalikes propose research leads, not accepted relations. Use negative evidence and non-target examples; evaluate on held-out accounts and avoid homogeneous source bias. Future graph algorithms can compare top-k retrieval against rule-only baseline; don't equate similarity with demand.

| Event | Potential opportunity (hypothesis, not fact) | Evidence needed / invalidation |
|---|---|---|
| Warehouse/factory expansion | Inventory and production reporting | Planning/announcement + project stage; later completion or cancellation |
| Acquisition or new subsidiary | Consolidated financial numbers | CCPC/company announcement, then completion evidence and actual group scope |
| ERP implementation/change | ERP–Excel–Power BI integration | Named dated vendor/customer case study, job posting with explicit system; already solved need is possible |
| Finance/reporting/ERP recruitment | Reporting automation or interim analytical support | Current job ad specifying responsibility, not a generic hire |
| New award/distribution agreement | Stock, customer and profitability reporting | Award/supplier/contract stage, not total turnover |
| Multiple operating sites | Branch/site reconciliation | Confirmed operator/site links, not just addresses |
| Explicit manual reporting or disconnected systems | High-priority discovery hypothesis | Direct credible statement; mark resolved if implementation completed |

Store `event_occurred_at`, `announced_at`, `status`, `observed_at`, evidence and `opportunity_hypothesis` separately. Source mentions from one press release count once. Avoid reporting regulatory issues as evidence of wrongdoing or using unrelated sensitive information. No synthetic pain points asserted as fact. Graph queries: qualified accounts with recent evidence-backed events; unqualified neighbours with missing financials; accounts with confirmed ERP and current finance role; missing eligible business contact channel; stale role/ownership conflicts; source precision/yield by cohort.

## 6. Evidence, ranking and reliability

### 6.1 Source grades

A: authoritative source for the specific field (official register for legal identity; scoped financial statements for turnover; current first-party publication for role/contact). B: reliable dated independent reporting or documented trade directory for that claim. C: inferred/indirect or outdated observation; not sufficient for strict qualification. D: unsupported, ambiguous, stale or blocked. Official source is not universally authoritative for all fields; supplier lists do not prove turnover. Evidence hierarchy, not arbitrary 0–100 probability. Each fact requires scope, date, origin and locator; independent origin means not a repost or derived vendor. Prefer explicit dated updates over older records; keep conflicting claims visible and do not silently reconcile incompatible units/scopes. Use confidence only as a calibrated probability after label validation; otherwise use transparent rule-based grades.

### 6.2 Lead priority separated from qualification and contact validity

- Hard ICP gate is not bypassed by high sales score. Provisional and stale accounts separate.
- Proposed commercial priority out of 100: operational relevance 30, evidence-backed recent change 25, technology fit 20, operational complexity 15, relevance of buying role 10. Assign each category through documented rubric (0 absent/unknown, partial evidenced, full strong evidence); unknown reduces priority but does not imply absence. Explicit negative signals (need already resolved, external purchasing authority, no-fit service) trigger review or penalty. Record component reason and source claim IDs. Use temporal decay on signals e.g. 90-day half-life as starting hypothesis; financial/role freshness gates are separate.
- Separate contact rank uses role relevance, recency, employer linkage, published-vs-inferred evidence, permitted channel, independent verification. Never turn evidence score into deliverability probability without validation. Report 3 scores/statuses: ICP eligibility, opportunity priority, channel evidence/verification. Marketing suppression is a hard veto.
- Learning loop: operator accepts/rejects claim, labels merge/split, confirms role/need through appropriate first-party interactions, records discovery outcomes; version weights and train on independent groups. Optimise reviewed useful opportunities per researcher hour, not sheer email count. No automated individual profiling using unrelated personal characteristics. Human review remains mandatory for material conflict or action.

### 6.3 Freshness and scheduling

| Item | Proposed default | Trigger / failure handling |
|---|---|---|
| CRO daily snapshot | Daily | Schema/hash diff; retain last good snapshot on failure |
| Financial index | Weekly catalogue check | New year/submission, amended accounts; re-evaluate affected entity |
| Procurement, news, planning, EPA | Daily/weekly as allowed | Change event; dedup origin; follow pending status |
| DAFM / FSAI / SFPA / membership lists | Monthly | Detect changed facility/member records; no assumption from absence until confirmed |
| Approved company websites / job pages | 30–90 days based on value | HTTP conditional request if supported; recheck on material event |
| Financial figures | 12-month review; flag >24-month FY end | New filings, acquisition, reporting scope change |
| Named professional roles | 90-day review; recheck before use | Employment change, bounce or contradiction invalidates old association |
| Published channel | 90-day review; shorter if high-risk/stale | Recheck source removal or job move; suppress while ambiguous |
| DNS | Per TTL, capped 7 days for active candidates | Transient errors retry later, never invalid on timeout |
| Independent mailbox assessment | 30 days or provider terms, before use if stale | Not performed without authorisation; unknown not valid |
| Privacy notice and suppression | Event-driven, every read/export/action | Stop marketing-related processing immediately when objected to |
| Source access terms / licence | Quarterly and on changes | Pause affected adapter, quarantine outputs and reassess |

Intervals are proposed operational defaults, not publisher refresh promises or legal retention requirements. Review freshness relative to actual publication date; a newly fetched old document is not fresh. Negative source lookup is not proof of nonexistence; store attempted coverage. Use queue priorities (new qualified signal, expiring evidence, missing key financial fields, novel candidate) and bounded budgets. Revisit high-value unresolved accounts when a new source appears rather than repeatedly querying same no-result pages.

## 7. Data interfaces and orchestration

### 7.1 Adapter contract

`discover(cursor, filters) -> records, next_cursor, source_metadata`; `fetch(ref, policy, budget) -> snapshot | blocked | transient_error`; `parse(snapshot, version) -> observations[]`; `resolve(observation) -> entity_candidates[]`; `persist(claims, evidence, run_id)` transactionally; `verify(channel, budget, consent_policy) -> VerificationEvent`. All calls use typed schemas, UTC timestamps, typed nulls, per-source cursor checkpoint and explicit error type. Idempotency key combines source, native record ID, snapshot hash, parser version. Retry does not create duplicate claims or repeat paid actions. Resume after crash from last committed checkpoint; dead-letter queue records parser errors and requires operator review for schema changes. Job locks avoid duplicate worker updates; bounded concurrency per publisher with an overall daily quota and cancellation. Store request/response metadata without secret tokens or personal queries in general logs.

### 7.2 Proposed public-internal API (private auth required)

| Endpoint | Function |
|---|---|
| GET /v1/accounts?status=qualified&sector=manufacturing | Filter and page accounts; include as-of date and source quality |
| GET /v1/accounts/{id}/dossier | Current facts, financials, people, site relations, hypotheses and conflicting evidence |
| GET /v1/accounts/{id}/graph?depth=2 | Authorised limited subgraph; exclude suppressed personal data |
| GET /v1/claims/{id}/evidence | Source links, locators, dates and origin; no raw restricted documents |
| POST /v1/research-runs | Create bounded run with explicit source policy, cost ceiling and cohort; idempotency key |
| GET /v1/runs/{id} | Progress, stage, attempts, budget and errors |
| POST /v1/reviews/{id}/decisions | Accept/reject/correct/merge/split with reviewer rationale |
| POST /v1/suppressions | Suppress person/channel/account and invalidate export cache |
| GET /v1/exports/{id} | Authorised versioned CRM-ready dataset; suppression recheck on download |
| GET /v1/source-health | Source coverage, last success, failures, terms expiry and quota |

No public bulk-contact or unauthenticated graph endpoints. Separate service roles for read, worker writes, reviewer and administrator. Default no outbound action API. Export one row/account plus linked contact/evidence sheets or CSV tables with stable IDs. Include CRO no., company/domain, sector, scope, financials and FY/date, employees/range, name/title/role date, permitted channel type/value, published/inferred status, mailbox status/date, evidence URL/locator, opportunity hypothesis, scores and review status. Keep provisional/unresolved exports separate; unverified inferred email restricted to review export, not outreach-ready export. Add source attribution, as-of timestamp and coverage summary. Escape spreadsheet formula injection; limit/record access. CRM integration later, opt-out sync bidirectional and dry-run preview; no send/sequence actions.

## 8. Security, privacy and legal operation

This is architecture guidance, not a legal determination. Before enabling personal contact collection or outreach, record lawful basis (including documented legitimate-interest assessment where appropriate), purpose, necessity/balancing, reasonable expectations, source restrictions, processor agreements, international transfers and privacy notice. Public availability is not consent or permission for unrelated reuse. Under [GDPR](https://eur-lex.europa.eu/eli/reg/2016/679/), Articles 5, 6, 14 and 21 are especially relevant: minimise, keep accurate, specify retention, inform when collected indirectly (normally within a month and by first communication if earlier, subject to statutory exceptions), and stop direct-marketing processing following objection. Implement privacy request intake, identity verification without unnecessary additional data, access/correction/erasure and review deadline. Assess whether a DPIA is required before scaling systematic collection. Keep corporate-only discovery separate from personal enrichment; do not collect at national scale just because possible.

Irish ePrivacy [S.I. 336/2011 Regulation 13](https://www.irishstatutebook.ie/eli/2011/si/336/) and [DPC guidance](https://www.dataprotection.ie/en/faqs/direct-marketing/what-rules-apply-electronic-direct-marketing) govern electronic direct marketing. There are specific rules for business addresses and commercial/official activity, objections, telephone and mobile contacts; confirm current requirements with qualified Irish advice before outreach. Design conservative channel-specific permission gates, no unsolicited mobile marketing without applicable consent, and appropriate landline NDD opt-out checks. No email to addresses marked restricted or suppressed, no test messages for verification. A public record from procurement, EPA or hiring may be published only for that context. Keep it as corporate evidence where appropriate and do not repurpose its personal contact fields without review. Maintain source registry allowed-use policy and record permission decision. Do not sell or publish this internal database.

Privacy-by-design: propose 90-day refresh/review for active named records and 180-day deletion/review for unengaged/stale personal claims unless justified; this is a policy proposal, not a legal safe harbour. Define deletion for raw snapshots, derived graph, search/vector indexes, caches, exports and processors. Retain minimal protected suppression key (e.g. keyed HMAC with restricted key access) where justified to prevent rediscovery/recontact; do not store a reversible marketing profile of an objector. Apply suppression before enrichment, scoring, exports and any integration. Backup restoration must reapply deletion/suppression events before service exposure; expiry and legal holds documented. Never leak raw personal details to AI prompts by default, telemetry, tests or public Git repos. Mask UI for reviewer roles as needed.

Network and application controls: isolated crawler and document workers with egress proxy allowlisted host/path/method, DNS pin/revalidate on connection and each redirect, deny private/link-local/metadata/IP literals, HTTP(S) only, no cookies/credentials across origins, quotas, compressed-size limits and safe file type sniffing. Treat web content as hostile; strip scripts, macros, active PDF content; parse sandbox with CPU/memory/time limits. Validate outbound calls and schemas; protect against prompt injection, XXE, zip slip, SSRF, formula injection and stored XSS. No arbitrary URL fetch exposed to UI. Secrets from local environment/vault, encrypted at rest and in transit, least privilege, audit logs, EU data hosting if cloud used, backup encrypted with restore drills. Dependency pinning, SBOM and security scans; release gates for vulnerabilities. No paid purchase or external data transfer without operator approval. Monitor budget and provider permissions; if unexpected restrictions stop affected task and surface alternative permitted sources.

## 9. Reliability and scale

Initial single machine (Windows with WSL2/Docker or Linux), proposed 4–8 vCPU, 16 GB RAM, 100 GB free storage with bounded retention, benchmark before committing. Local DB and workers on private network, one concurrent CRO bulk ingest, proposed 1–2 requests per host and globally bounded 4–8 fetch workers or stricter source limits. These are capacity starting points, not throughput promises. Use streaming decompression, incremental Parquet partitions, indexes on CRO/domain/claim subject/expiry, partition events only when measured. Avoid full-graph browser render; per-account bounded neighbourhood and aggregate charts. Use EU VM/container deployment only after local validation, no auto deployment or exposed DB. Scale workers independently before choosing graph database or distributed processing.

Observability: source success/error/429 rates, latency, records fetched/parsed/changed/rejected, schema drift and empty snapshot alerts, source-origin diversity, identity review load, qualification unknown rates by segment, candidate email support/verification rates, source marginal yield, age distributions, budget cost per useful prospect, suppression gate failures. No personal data in metrics labels. Audit every rule/model/parser version and job input/output manifest. Alert on stale feeds, parser yield drops, rising ambiguity, source terms changes, privacy SLA, unapproved spend or leaked data. Circuit breakers per source, retry transient failures with bounded exponential backoff+jitter, no retries on access denial. Maintain last-known-good state marked stale, not current. Backup daily encrypted; proposed RPO 24h/RTO 4h after tested restore; test recovery, replay idempotency, job interruption, rollback of migrations and re-projection. Data deletion rights take precedence over immutable history. No assumption of continuous uptime until live deployment and monitoring.

## 10. Testing and evaluation

Use the existing 47-record experiment only for regression and migration. It has already been seen and tuned on. Freeze a new benchmark using unseen companies, group-disjoint train/validation/test, a trusted independent evaluator keeps reference emails and labels inaccessible to enrichment code (even logs or embeddings). Record input seed only approved name/company/domain for contact-recovery benchmark; separate autonomous company-discovery benchmark with no known names. Use time cutoff and independent evidence for truth; commercial provider outputs can be wrong or stale. Compare rule baseline, waterfall only, added parallel/doc mining, patterns, consensus, entity resolution, adaptive ranking, graph expansion, verification. Run ablation with frozen budgets, fixed cohorts, source permissions and comparable timestamps; don't attribute incremental gains to a module without controlled test. Track:

| Metric | Definition / proposed gate |
|---|---|
| Identity precision | correct accepted links / audited links; proposed >=98% on labelled test, lower-confidence manually reviewed |
| Qualification precision | correct qualified accounts / audited qualified accounts; target >=95%; missing evidence never passes |
| Qualification coverage | qualified / candidates and unknown breakdown; no forced yield target |
| Novelty | deduplicated genuinely new accounts, excluding all reference/CRM accounts |
| Top-1 exact match | reference email equals first candidate / all benchmark records with reference email, including abstentions |
| Top-k recall | any of <=3 candidates equals reference / same denominator; never confuse with top-1 |
| Published evidence recovery | exact person/address independently sourced / reference records |
| Independent verification coverage | assessed channels / relevant candidate channels; catch-all/unknown reported separately |
| Verification precision | independently confirmed valid channels / audited provider-valid channels, if lawful ground truth exists |
| False association rate | misattributed person/company/domain in accepted channels; must be measured and corrected |
| Freshness | fraction meeting per-field freshness targets and time-to-update after source change |
| Graph expansion yield | distinct newly qualified neighbours / reviewed expansion candidates; compare with non-graph discovery |
| Commercial usefulness | accepted relevant leads per reviewed hour, discovery call feedback and later conversion |
| Cost | compute/time, paid source requests and EUR per verified actionable prospect; zero paid budget initially |

Regression tests: schema drift, header/BOM/ZIP parsing, nulls and duplicate records, NACE version and legacy codes, company aliases/same-name/dissolved entities, person collisions/job moves, group scope, threshold boundaries (19,20,249,250; EUR 4,999,999 vs 5,000,000), revenue units/comparatives, cross-domain links, copied evidence and conflicting titles, stale/archived records, null MX vs timeout/implicit MX, catch-all, invalid and unknown, unsafe URL/redirect/DNS rebinding, suppression across ingestion/replay/export/restore, CSV formula injection, budget abort, API timeouts, retry idempotency and concurrent merge. Unit/property/fixture tests plus contract integration with permitted real sources and one end-to-end live pilot. One proportional full verification pass per implementation wave after internal clusters complete, not redundant full CI per section. Freeze architecture before tightly coupled implementation.

## 11. Operations and cost control

Monthly operating cost depends on runtime, storage, search provider, OCR, LLM and any filing/verification requests. Free public datasets and open-source packages reduce licensing expense, not workload. Use existing local hardware and approved free access for pilot; no assumed API allowances. Check source caps and compute cost. CRO ordinary image price currently documented €2.50 (example: 30 images = €75; 100 = €250, assuming one image/company and unchanged fee), with no guarantee turnover is disclosed. Do not buy at scale; require operator-approved shortlist and document access. Verify commercial provider prices and credit rules before any action; current configured budget EUR 0. Keep cost ledger with estimated vs charged, request ID, idempotency, provider, remaining credit and blocked state. Paid step is a separate optional gate, never mandatory for entire run. No automatic subscriptions, sending or calls. Estimate researcher-hours and false-positive cost as well as monetary spend.

Deliverable per review week: new qualified accounts, high-priority evidence-based signals, missing financials, contact channel confidence/verification, suppressed/changed records, source health, paid and compute usage, review queue. The system should surface at most a manageable number of leads (operator configurable) instead of flooding sales with uncertain data. Keep evidence and rights links in every export.

## 12. Implementation boundary

The system described here has not been built or deployed. It is an engineering design grounded in inspected v1 outputs and current source documentation, with a machine-readable registry and build plan. No additional downloads, contact enrichment, paid purchases, source crawling, mailbox tests or deployment were executed as part of this design. The existing code and supplied datasets remain unchanged. The source list is intentionally broad but not exhaustive; availability, current terms, field yield and integration behaviour must be tested before activation. Live acquisition, independent mailbox verification, privacy review, document access and a fresh benchmark are release blockers. See the accompanying build plan for ownership and gates.
