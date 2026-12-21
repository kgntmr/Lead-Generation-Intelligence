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

Migration 0019 adds owner/actor-scoped `sales_studio_runs` with no DELETE grant.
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

## Pilot boundaries / follow-ons

This release does not implement autonomous web discovery, local-to-cloud
synchronisation, scheduled AI research, a full adaptive investigator,
independent accuracy evaluation, or contact verification. Existing KLI
approved-source research and import pipelines remain separate and available.
Next, design the company-level evidence-discovery job using reviewed existing
source adapters, followed by human evidence review, independent benchmarks,
and opt-in scheduling. No new contact discovery or verification automation is
introduced. No changes to the existing market skill or automation.
