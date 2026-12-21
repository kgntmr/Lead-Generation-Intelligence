# Research Studio — owner-only pilot

Research Studio is a model-independent company-evidence assessment layer on the
existing Leads owner workspace. It does not create another knowledge graph.
The current imported market graph remains authoritative; the operational sales
projection and its suppression rules remain unchanged.

## Configure a model

No model is enabled by default; no new paid service is provisioned. The Railway
lead-api service may be configured by its operator with a JSON array in
`KW_STUDIO_PROVIDERS`, e.g.:

```json
[{"id":"my-model","label":"Approved model","base_url":"https://your-approved-provider.example/v1","model":"provider-model-id","key_env":"KW_STUDIO_KEY_MY_MODEL"}]
```

Set `KW_STUDIO_KEY_MY_MODEL` privately to the provider credential. Never put
credentials into the repository, UI, model prompt or logs. Choose a provider
whose data handling and cost you approve. A compatible endpoint must implement
Chat Completions with non-streaming JSON responses and accept max_tokens.
Providers with proprietary-only APIs need a compatible gateway; not every
model advertising compatibility has been verified.

The owner chooses a sector and objective, then explicitly runs an assessment
or synthetic benchmark. Runs are durable, scoped to the authenticated owner,
limited to one active run and ten calls per rolling 24 hours. A repeated request
key returns the original run; no hidden retries, fallback, model tools or
scheduled calls. Interrupted runs are marked when the next run is requested.
The server sends opaque candidate IDs and numeric employee/revenue ranges only.
Missing evidence stays unknown. The deterministic fit rule is shown alongside
each model decision. Fit refers to the numeric target criteria only, not buying
intent, factual validation, contactability or complete commercial suitability.

## Komova

Existing authenticated MCP transport advertises owner-only `studio_config`
and `studio_runs` when the sales projection is enabled. To explicitly allow
model calls via Komova, set `KW_STUDIO_MCP_EXECUTE=1` on lead-api (in addition
to its existing MCP config). This is an operator spending-authorisation switch;
keep disabled until the owner has reviewed the provider, budget and Komova
approval behaviour. The caller must be an owner and should ask for confirmation
before a call. UI and MCP share identical run records and limits. Restricted
sessions cannot discover or call these tools.

## Docker / local models

The same adapter runs a synthetic benchmark without a database:

```powershell
docker build -f deploy/Dockerfile -t kli-studio .
$env:KW_STUDIO_PROVIDERS='[{"id":"local","label":"Local model","base_url":"http://host.docker.internal:11434/v1","model":"YOUR_INSTALLED_MODEL","key_env":"KW_STUDIO_KEY_LOCAL"}]'
docker run --rm -e KW_STUDIO_PROVIDERS kli-studio python -m lead_engine.studio_model local
```

Start Ollama or another compatible service on the host first, reachable only
from your local trusted network/container. The model must already be installed.
The same CLI works with HTTPS providers and explicitly passed credential env
variables. This command runs the fixed synthetic benchmark, not a local research
crawler; cloud execution does not tunnel into a user's PC. Docker is optional.

## Deployment and verification

Migration 0019 adds owner/actor-scoped `sales_studio_runs` and `sales_studio_evidence` with no DELETE grant.
Apply via the existing coordinated bootstrap and API rollout; verify revision
and role checks, then deploy API and any service using the exact revision check.
Back up using the existing recovery process; rollback requires coordinating
the schema revision with the prior API readiness contract. Do not delete the
new table or records casually. No change to import or contact worker behaviour.

Run the unit, PostgreSQL and browser suites before deployment. To smoke test
live, first sign in as owner and confirm Research Studio displays the
no-provider state; sign in as an employee and confirm neither nav nor API is
accessible. Configure a reviewed provider, run the synthetic benchmark,
then a bounded graph assessment; inspect agreement, evidence ranges and run
history. Verify no source graph mutations. Compare models on the same six
synthetic cases (rule agreement and latency); this is not independently
labelled market accuracy.

## Autonomous public company research and reviewed enrichment

Web research runs without a model or paid search. The operator must explicitly
configure a current standing approval in the lead-api environment:

```json
{"approved_by":"owner","permission_ref":"reviewed-public-company-source-policy","expires_at":"2027-01-19T00:00:00+00:00","directories":[]}
```

Set this JSON as `KW_STUDIO_WEB_APPROVAL` only after reviewing source terms and
authority. Replace the illustrative expiry and optionally supply up to three
reviewed exact HTTPS public directory URLs. The graph-linked website must have
an observed/corroborated self-attributed claim with no conflicting website
domain, rejected scope or active suppression. Pending website claims are
not treated as verified ownership. All extracted values remain proposals.

Choose "Discover and enrich company evidence". The API reserves the run, then
a background task rotates up to three companies in the selected industry and
fetches the home page and at most two relevant linked company pages per firm.
It checks robots.txt separately, uses pinned public HTTPS only, paces host requests and defers hosts already attempted in completed runs during the last 24 hours. Limits the
entire run to 18 requests, 1 MB per response and a two-minute acquisition
deadline, rejects access barriers, and never opens contact/team pages,
follows cross-site redirects, fetches directory-listed external sites, or
retains raw pages. The optional directory pass parses explicitly typed
Organization JSON-LD/microdata entries as unresolved company candidates.
Known exact company names and repeated candidates are filtered. Unresolved
candidates are not automatically inserted into the authoritative graph.

Extraction accepts only structured, name/domain-matched employee or EUR revenue
ranges, narrowly stated first-party staff/annual revenue figures, and a closed list of explicitly self-reported ERP/reporting products. Technology signals are not evidence of buying intent. It stores
numeric values, source URL, content hash, retrieval time and extraction method.
Measurement periods are unknown unless independently validated; conflicting
or differing figures remain separate. No contact extraction or personal-data
collection is performed. JavaScript-only pages and arbitrary prose are not parsed. PDF extraction is
available through the optional isolated P2 document service below; absent facts remain unresolved.

The owner may accept/reject each proposed observation in run history. The
review creates an owner-scoped supplemental evidence record visible in the
company inspector, without modifying an immutable imported graph version.
Only unambiguous current-version reviewed values fill missing numeric fields
in later model assessments, never replace pre-existing bounds. Older evidence
is displayed as prior-version context; blocked companies are withheld. The
run is idempotent and interrupted on approval/graph version changes or after
a stale five-minute lease; process restart does not trigger a retry.

Komova may start this same bounded web job when `KW_STUDIO_MCP_WEB=1` is
explicitly configured (separate from paid model execution). Call
`studio_run` with mode web, provider public_web, sector, limit 1–3, and a
unique request key; poll `studio_runs`. Review remains in the owner UI.

## Pilot boundaries / follow-ons

Open-ended search engine discovery, automatic new-company graph insertion,
scheduled unattended runs, local-to-cloud graph sync, and
independently labelled accuracy evaluation remain follow-ons. Existing KLI
approved-source research and import pipelines remain separate and available.
No automatic outreach, personal contact enrichment, mailbox verification,
or changes to the existing market skill or automation are introduced.

## Completion wave (P0–P7)

See [frozen completion criteria](RESEARCH-STUDIO-COMPLETION.md). Old provider
configuration remains valid. Optional fields: `context_length` (default
8192), `max_output_tokens` (128–1200, default 1200), `capabilities` (currently
chat and json), `input_price` and `output_price` (USD/million tokens),
`max_cost` (USD/call). Declare all three prices/limit together; zero is
appropriate only for an owner-confirmed zero marginal fee endpoint. Context
and estimated cost are checked before dispatch using a conservative byte
allowance. This is not a guaranteed provider billing cap; provider-specific
charges/tokenization are outside the adapter. Missing usage is unknown.
The adapter accepts OpenAI-compatible chat-completions endpoints, not every
model/proprietary API.

The versioned discipline and six frozen rule cases are shared by the UI and
portable runner. Benchmark receipts include fit and research-action agreement,
elapsed time, usage and configured estimated cost. Invalid responses fail
closed. Contact discovery, person-link accuracy and independent market accuracy
are explicitly unmeasured by these synthetic cases. The owner can compare
receipts in run history. The source-method panel counts distinct accepted and
rejected observations from current-version reviews (latest 1,000, excluding
blocked companies); it is a review yield, not a population accuracy estimate.

Set `KW_STUDIO_AUTO_SELECT=1` only if desired. Auto is a research-only user
choice, not a schedule. Requires a recent (seven-day) matching provider
configuration and discipline benchmark, 6/6 fit and 6/6 research-action
agreement, reported usage, and a known configured cost bound. Choose lowest
estimated benchmark cost, then measured latency, then stable provider ID.
A newer failed benchmark disqualifies a provider. No fallback or implicit retry.
Costs and real provider compatibility must still be validated by the owner.

### Portable Docker runner

Create `deploy/studio-private` privately; give the non-root container user
(UID 10001) access to the directory on Linux. Keep inputs and outputs out of
source control. Use distinct result filenames; the runner refuses overwrite.
Configure only the approved model endpoint and key (if required).

```powershell
docker compose -f deploy/studio.compose.yml build
docker compose -f deploy/studio.compose.yml run --rm studio benchmark local /work/benchmark.json
docker compose -f deploy/studio.compose.yml run --rm studio assess local /work/companies.json /work/assessment.json
docker compose -f deploy/studio.compose.yml run --rm document /work/annual-report.pdf https://example.org/annual-report.pdf "Example Ltd" /work/document-facts.json
docker compose -f deploy/studio.compose.yml run --rm studio domain example.org /work/domain.json
```

Company input is a JSON list (max ten rows) of opaque candidate IDs like
`C1` and numeric/null `employees_low`, `employees_high`, `revenue_low`,
`revenue_high`. No personal or graph data is required. The PDF command
takes a privately supplied, owner-reviewed source document (1 MB max) and
source URL, uses the existing resource-limited parser in a no-network,
no-credential container, and outputs page-attributed company statements
only. All are pending review; the supplied URL is provenance, not proof of
download or ownership. The owner crawler can process bounded corporate PDFs when its isolated
P2 document service is configured; there is no automatic graph merge. The domain command returns routing diagnostics only,
not mailbox deliverability. Existing reviewed employer patterns/syntax
and authorised separate local Reacher workflows remain unchanged
(`email_patterns`, `mail_routing`, `local_reacher`, `deploy/reacher.compose.yml`).
No new automatic personal-contact processing.

Cloud operation uses the existing API and migration; local Compose is a
portable job runner, not a second sales database. No live credentials, paid
services, schedules, model compatibility or independently adjudicated results
are implied by package tests. Open-ended search, autonomous contact
enrichment, automated local receipt import, and genuine market benchmarking
are not implemented by this scoped completion.

## P2 integrated document research

The frozen P2 increment is implemented in the same owner-only Studio web run.
One explicitly configured private document service processes at most one
linked corporate PDF per company, within the existing three retrieved
pages/document attempts per company, 18 network requests and two-minute
acquisition deadline. It shares the existing HTTPS pinning, robots checks,
host pacing, graph version and suppression checks. Only conventional
same-site annual report, financial results, company profile and sustainability
report PDF paths are eligible. Cross-site files, team directories, arbitrary
download links, password-protected/oversized documents and unsupported content
are skipped. The parser limits pages/text, CPU, memory, process duration and
network access. Its receipt includes page locator, exact received source URL,
SHA-256, company-only typed facts and unknown measurement period.
No document text or personal contact fields are persisted.

Discovery accepts typed Organization records in JSON-LD, microdata and
typed ItemList records at exact owner-approved directory URLs. A directory can
have multiple explicitly approved pages on the same host; no unauthorised
pagination or candidate-site fetch occurs. Normalized known company names and
known website hosts, including suppressed graph companies, are filtered.
Candidates remain unresolved, not automatically inserted. Source attempts,
failure outcomes, PDF counts and still-missing evidence are shown in run
history. The existing owner acceptance flow applies equally to PDF facts;
graph base and P3 remain untouched.

### Optional private parser deployment

Use the existing pinned image for a dedicated service named
`studio-document` (Railway private hostname
`studio-document.railway.internal`) with start command:

```sh
uvicorn lead_engine.studio_pdf:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log --limit-concurrency 4
```

Set `KW_STUDIO_PDF_SECRET` to an independently generated 32–128-character
base64url-style random secret in the API and parser services only. Give the
parser **no database credentials, AI keys, shared disk, public domain or
public TCP proxy**. On Railway use private networking; on local Compose the
overlay creates an internal-only parser network and limits memory/processes.
Configure the API `KW_STUDIO_PDF_ENDPOINT` with
`http://studio-document.railway.internal:8000` or the Compose equivalent
`http://studio-document:8000`. The client accepts only these exact internal
destinations, refuses redirects/proxies, uses authenticated bounded requests,
validates typed parser responses and recomputes document hashes. No parser
credentials or document bytes are returned to the browser. The service
remains disabled unless configured; HTML research is still available.

Local command (with existing private pilot environment configured):

```sh
docker compose -f deploy/compose.yml -f deploy/studio-pdf.compose.yml --profile pilot up -d --build
```

The parser's child network isolation is defense in depth, not a general
filesystem sandbox. Keep the dedicated service free of other service secrets.
The standalone no-network PDF command remains supported. Verify authenticated
/health and real owner-approved PDF research in the deployment environment
before activation. No live source or service provisioning is performed by tests.

### Remaining P2 integration inside the frozen source policy

The same exact approved directory/publication URLs now support dated,
typed Article/NewsArticle/Report company subjects (`about` Organization).
New company candidates remain unresolved. When a dated publication matches
both the name and website family of a selected graph company, typed numeric
observations are offered for contextual evidence review. The date of the
publication is retained; the measurement period remains unknown. Publication
context cannot fill current staff/turnover bounds even after owner approval.
No author/person extraction, free-text mining, open-ended provider search,
unapproved source fetch or automatic new-company insertion is introduced.

Existing graph role evidence is surfaced as owner-only aggregate observed,
pending, historical and conflicting identity counts. Eligible direct phone
and email counts reuse the sales graph's existing suppression, expiry and
import-recency checks, restricted to the current graph version. Company
fallback types remain separate. Existing company-to-company relationship
claim count and numeric fit are shown alongside ERP and staff/revenue
research. These are existing evidence inventories, not new contact findings
or verified identity/relationship accuracy. The read-time summary recomputes
after suppression; values and individual identifiers do not enter model
prompts or run receipts.

The company research rotation examines a bounded window (three times the
existing selected-company limit), prefers a currently usable unvisited
site and missing qualification evidence, and incorporates owner-approved
current bounds without rewriting the graph. Exact approved publisher URLs
are tried in an adaptive order: untried sources first, then recorded
candidate yield per request over the latest 30 completed owner web runs.
Current host cooldown, three-company limit, 18 requests, approval expiry and
two-minute deadline remain unchanged. Candidate yield is not verified lead
accuracy. The existing separate professional research pipeline is preserved;
Studio does not automatically invoke new contact discovery or mailbox
verification. Independently labelled live quality and the P3 integration
remain separate acceptance work.

### P2 professional and relationship evidence integration

The existing graph context holds same-name distinct IDs and competing current
role titles for owner review rather than merging identities. Coverage counts
distinct people with eligible existing channels and non-conflicting role evidence
for the exact company; company fallbacks are separate. The owner can open the
existing account evidence when available. This is not new person discovery or
contact collection, nor a claim of independent attribution accuracy.

Matched first-party organization structured data can propose explicit parent
and subsidiary relationships. Both counterpart name and self-attributed website
must uniquely resolve to an existing unsuppressed company. The source URL,
digest, unknown measurement period, direction and existing-link indicator are
retained for owner review. An inverse existing parent/subsidiary link is counted
as existing evidence, not a new relationship. Unresolved parties are counted,
not retained. Suppressions apply on review and subsequent reads. Accepted
evidence appears in the company inspector as a supplemental relationship
proposal, never an automatic canonical edge or change to the imported graph.
No additional network requests or sources are introduced.

## P3 — existing contact evidence and separate verification history

The existing owner company evidence panel adds distinct-person coverage for
published email and attributed mobile claim records: current eligible projected
evidence, review required, stale, historical and unresolved. Counts may overlap
across categories (a person can have both old and current observations).
Current projected evidence requires the exact employer, a non-conflicting role
and an eligible current-version sales contact bound to that claim. Other
published observations are not promoted. Restricted/shared evidence remains
excluded, suppression is reapplied on every read, and historical or stale
observations never become eligible channels. The existing 30-day contact
freshness ceiling and source review_due are retained. The existing front-desk,
email pattern and DNS/MX workflows are unchanged. Studio exposes no contact
values in its research summary and sends none to a model.

For a **separately approved existing legacy claim**, the operator can use the
same verifier-role database connection and existing local workflow to export
already-recorded Reacher history without making a network request:

```powershell
kw-reacher --claim-id REVIEWED_CLAIM_ID --history --output history.json
docker compose -f deploy/studio.compose.yml run --rm studio reacher-history /work/history.json /work/history-reviewed.json
```

Place the private history file in the existing studio-private mount first.
Use unique output filenames; files are not overwritten. The history export
requires the existing claim's eligibility and emits no contact address,
provider secret or claim identifier. The portable review validates receipt
shape, recalculates expiry, separates synthetic from live local results and
retains up to 100 receipts (reports truncation). It is an operator-supplied
receipt, not independently authenticated external evidence. Stale, catch-all,
reported invalid or inconclusive results require review; provider-reported
valid is not delivery or ownership confirmation. No automatic repeat checks,
model calls, imports or live SMTP checks are triggered. The legacy verifier
and portable market graph have different claim-ID namespaces, so no automatic
association or cross-database read is attempted; a graph contact remains
mailbox-unverified by this Studio flow. This preserves current database roles
and immutable research graph history; no schema or deployment changes.
