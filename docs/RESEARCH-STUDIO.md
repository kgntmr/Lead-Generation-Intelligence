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
collection is performed. JavaScript-only pages, PDFs and arbitrary prose are
not parsed by this pilot, and absent facts remain unresolved.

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
scheduled unattended runs, PDF extraction, local-to-cloud graph sync, and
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
download or ownership. The live owner crawler remains HTML-only; no automatic
PDF fetch or graph merge. The domain command returns routing diagnostics only,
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
