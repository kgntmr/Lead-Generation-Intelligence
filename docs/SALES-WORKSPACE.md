# KomodoWorks Sales Intelligence Workspace
The root path serves the brand-aligned sales workspace. Deploy the public host
with `KW_SALES_WORKSPACE_ONLY=1`, `KW_MCP_ENABLED=0` and
`KW_KOMOVA_CHAT_MCP_ENABLED=0`. The app then exposes only authentication,
sales endpoints, sales assets and health checks. Legacy research UI, endpoints,
MCP and token issuance are blocked; the private research implementation remains
for offline or separately authorised deployments. The Komova/OIDC authentication mode and
session origins are unchanged. Existing research roles are not automatically
sales staff. The owner explicitly grants sales access to an existing identity
subject (for Komova: `komova:<upstream account ID>`). An enrolled subject is scoped
to sales instead of legacy research. Revocation is retained and prevents fallback
to legacy search or MCP access. The owner continues to be derived from the
existing upstream authorisation policy. Sales managers can be introduced later;
there are two workspace roles in this release.

## Deployment and private-data activation
1. Apply migration `0015_sales_workspace` using the existing migration principal.
   It creates empty RLS tables; it does not require CREATEROLE, touch research
   claims, or load a real dataset. Existing runtime gets only a membership lookup
   grant, never access to projected named contacts.
2. On an explicitly approved administrator session, create a **distinct** sales
   runtime principal using `deploy/provision_sales.py` (or the normal fresh
   provisioning script and optional `KW_SALES_API_DB_PASSWORD`). Do not rerun
   provisioning against existing login names; use the existing credential rotation
   procedure. All credentials stay in the private environment.
3. Set `KW_SALES_ENABLED=1`, `KW_CONTACT_PROCESSING_APPROVED=1`, and
   `KW_SALES_DATABASE_URL` (dedicated sales runtime principal, same database).
   The app checks role isolation, RLS and database identity. Without approved
   configuration the branded shell reports the sales projection unavailable;
   private research is unaffected.
4. Privately materialise the latest reviewed portable KLI market archive. Run
   `python -m lead_engine.sales_import /private/KLI-Market-Live.zip --library-version VERSION`.
   It validates the data-only archive checksum and SQLite integrity; dry-run
   reports counts and SHA256 only. It never writes to the database.
5. The operator must independently reconcile universal graph and production
   suppression feeds, resolving identity mappings between the two systems.
   Prepare a private JSON suppression manifest containing `checked` (today's
   ISO date), `complete: true`, and `graph_ids` (portable entity IDs for every
   applicable suppression, including resolved alternate identities). Do not
   attest completeness if the feed is missing or unresolved. Keep the manifest
   and dataset outside this public repository.
6. After explicit owner approval, set `KW_SALES_IMPORT_APPROVED=1` and invoke the
   same command with `--apply --expected-digest SHA256 --suppression-manifest /private/reconciled.json`
   and the private operator `KW_MIGRATION_DATABASE_URL`. The library version,
   digest and database transaction enforce monotonic full snapshots. Repeating
   the same version/digest is idempotent and can refresh the suppression
   reconciliation; suppressions are monotonic. A changed account/contact
   fingerprint withdraws approval; missing rows are inactivated without
   deleting assignment or activity history. Contact access fails closed after
   seven days without a reconciled feed; an exact reimport refreshes the
   reconciliation timestamp. Calendar expiry of each channel still applies.
7. Owner reviews company profile, evidence, current employer, objective fit and
   permitted business purpose and selects attributable contact channels.
   Predictions, historic, shared, ambiguous, expired, suppressed and generic
   contacts remain outside the import projection. Named direct business numbers
   are structurally checked with the existing phone parser; no contact is
   verified reachable. Owner reviews and assigns eligible accounts to active
   representatives. Employees manually record outcomes, schedule follow-ups,
   move non-terminal stages and submit corrections. Owner can resolve
   corrections conservatively (block, dismiss or retain for research), not
   change research claims from a sales note.

Production activation, actual graph transfer, provisioning, DNS and rollout
remain owner-controlled; a Git merge alone does not authorise an import. The
existing frozen KLI programme is unmodified. Keep owner-only research/export
and employee-only sales data separate. Never import live data into GitHub CI.

## Sales activity and accountability (0016)

The owner sees **Team activity** and each representative sees **My activity**.
Every call/email/meeting or follow-up completion uses an explicit activity type,
outcome and meaningful nonblank business note. The selected approved contact
must match the channel for calls and emails. Clicking a phone number or address
can prefill the log but never marks it done; no automated calling or sending.
A follow-up is closed only in the same transaction as its completion event.
A callback or booked meeting requires a due date. Wrong contacts, bounces and
do-not-contact outcomes preserve existing suppression controls. Existing legacy
records remain recorded with unknown method, not counted as completed calls or
emails. Completion of one activity is not a terminal sales outcome.

The feed shows immutable recorded time, employee, company, named contact when
available, method, outcome, note, linked follow-up status and owner feedback.
The owner can filter by employee, method, rolling 24-hour/7-day/30-day period
and unread status; read receipts are per owner identity. Feedback is append-only,
replay protected and visible to its activity's employee only while that account
is in their authorised scope. Owner history remains visible after suppression,
reassignment or retirement of an account. Counts represent manually reported
actions, not phone or mail-provider telemetry. Untouched and overdue counts
describe current assignments, separate from historical period metrics. Refresh
the feed to retrieve newly recorded actions. A representative cannot directly
change/delete activity history or write owner feedback.

Deploy migration `0016_sales_activity` from the existing migration principal,
after `0015_sales_workspace`. This adds three tables and scoped grants only;
do not re-run the one-time sales-user provisioning against the existing role.
Pre-deploy must pass the core and sales-principal checks, including append-only
grants for the new activity tables. No private market snapshot, contact details
or employee records are seeded by the migration.

## Design and verification
Brand files are reused from the owned KomodoWorks website: ink #0F1B1C, ivory
#FAF6EC, amber #FFB627, readable teal #117A68; Fraunces/Sora fonts with their OFL.
No CDN, browser persistent credential storage, automatically sent messages,
paid enrichment, SMTP probes, or client-supplied actor identity. Source strings
are displayed as text, links restricted to HTTPS or approved user-initiated
tel/mailto actions. The public workspace has no legacy research navigation.

Synthetic tests cover role and object isolation, owner review and assignment,
manual activity idempotency, due tasks, correction suppression, revocation,
portable snapshot filtering/replay, and real browser workflows. CI also checks
the existing PostgreSQL, OIDC, browser, performance and release-image gates.

## Employee accounts (0017)

In the sales-only workspace with the existing owner identity provider and an
approved sales projection, an owner opens **Team → Create employee**, enters a
name and work email, then privately shares the generated setup link. No Komova
account, SMTP configuration or automatic email is needed. The 48-hour link is
single-use, fragment-only, stored only as a SHA-256 digest; the employee chooses
a unique password (15–256 characters) using the link, then selects **Employee**
at sign-in. Existing owner and enrolled upstream identities remain supported
under **Owner / existing account**. Local accounts always receive `sales_rep`,
never research, management or MCP access. Invitations do not assign leads.

Passwords use random-salted PBKDF2-HMAC-SHA256 (600,000 iterations), with bounded
request size and process-local global/per-identity authentication throttling.
Employee sessions use an independent Secure, HttpOnly, SameSite=Strict cookie,
with an eight-hour absolute expiry; server restart invalidates sessions. CSRF
and same-origin checks apply to mutations. No local passwords are sent to the
owner identity provider. The dedicated sales database role is the only runtime
principal with access to local credentials; table RLS limits lookup to the
server-derived authentication context or owner. Passwords and raw invite tokens
are never returned in team lists or audit rows. Owner-issued password reset
invalidates old credentials, links and sessions; revoking a member immediately
blocks access, and re-enabling does not revive old sessions. Revoked pending
invitations must be reissued. Existing account assignments/history are retained.

Migration `0017_sales_employee_auth` adds the isolated credential table to the
existing projection and updates scope checks. No real employee is provisioned
by deployment. Email delivery and self-service password recovery are deliberately
not enabled; owners issue new links and share them through a trusted channel.

## Owner knowledge graph (0018)

The **Knowledge graph** navigation entry is available only in the authenticated
owner workspace. All graph endpoints additionally reuse the server's `admin`
dependency, existing CSRF handling, no-store responses, dedicated sales runtime
role and transaction-local owner flag. The deployment has one private sales
projection database for its workspace, not a shared multi-tenant graph: do not
reuse this implementation for independently hosted tenants in one schema
without a tenant key and corresponding RLS policies.

Data sources: the complete private Library research snapshot imported into
PostgreSQL, plus sales records, current membership, assignments and recorded
contact activity. Before the first full import, the view falls back to the
sales projection. People and companies use the same stable IDs across both.
The owner sees research-only identities and typed, attributed links even when
no approved contact channel exists; pending/historical/shared-context evidence
is labeled rather than represented as established personal connections.
Suppressed endpoints are excluded. Employee access remains the approved sales
subset only. Graph responses omit raw contact values, credentials, guessed
addresses and raw research payloads. The complete archive, including provenance
and journals, is retained privately as an immutable versioned backup in
PostgreSQL; the graph view reads indexed entities and claims.

POST `/v1/sales/graph/search`, `/query`, `/connection`, `/history` avoid names
and context in request URLs. Full market view pages 40 seed people, with up to
150 nodes and 300 links including context, or focus a one/two-hop neighborhood.
Truncation is indicated explicitly. Search returns at most 20 identities.
Graph layout is a bounded deterministic SVG force relaxation, no new package,
remote script, telemetry, browser storage or production data in static files.
Keyboard controls and the alternate list allow inspection without pointer use.

Migration `0018_sales_graph` adds append-only `sales_graph_connections` with
owner-only RLS, version checks, source/target/type, strength, provenance and
revision time. Undirected relationships canonicalize endpoints; directional
ones keep source → target. Add/edit strength and business evidence or retire a
link; type/endpoints are immutable identities (create a new link for different
endpoints/type). Archived revisions remain in the database; restoration of a
retired link is possible using its version via the API, not yet exposed in the
UI. Links with unavailable or suppressed endpoints are not returned, including
history. Manual evidence does not establish outreach permission. Do not enter
personal or restricted-purpose contact details in notes.

Release: deploy the additive migration using the authorized bootstrap principal
and then roll the matching API/runtime revision in coordination; previous
startup checks expect 0017 and may reject a restart on 0018. Confirm all
production services requiring `deployment.check_runtime` are on the matching
revision; the Drive importer has no need for the new table and receives no
new grants. Verify existing sales approvals/assignments/imports unchanged,
owner graph authorization and representative refusal, `kw_api` graph-table
access denied, owner-only append-only PostgreSQL policy, and Chromium tests.
No production deployment is implied by a PR. Roll back app/migration together
using a verified backup and an explicit recovery plan (do not drop live history).

Verification: `pytest tests/test_sales_graph.py tests/test_sales_workspace.py
 tests/test_sales_employee_auth.py tests/test_migrations.py` (browser and real
PostgreSQL jobs require their respective runtime), `node --check` on graph and
sales assets. Use synthetic fixtures only. No live graph data in GitHub tests.

### Market explorer enhancements (same release)
The full archive import indexes latest industry tags and evidenced employee and
EUR revenue ranges. Market filters select globally matching seed people or
companies, then retain bounded linked context. Numeric ranges must fit the
requested bounds; unknown values do not match. Role filters are title text,
not inferred seniority. Published contact filters use current sales eligibility;
the hypothesis filter means an unverified claim exists, not a deliverable address.
Industry clustering is a bounded SVG layout with a company/industry toggle.
The owner-only detail endpoint displays current eligible named channels, separates
unverified email hypotheses (address withheld unless exact current employer and
stable claim identity, with probable current affiliation labelled weak), labels historical contact counts without exposing values,
and attributes historical role and technology evidence. Company front-desk
context is explicitly separate. Suppressed identities and object contexts are
excluded. Raw archives are never sent to the browser. Evidence links are HTTPS
and only opened explicitly. The path explorer searches up to four documented
person-to-person edges, excluding shared context, account assignment and
contact activity; it is not referral permission or inferred personal access.
Timeline ordering is by recorded/check date with original period retained;
distinct neighbor counts are bounded and not a measure of real-world influence.

### Progressive-disclosure explorer

The owner graph opens in a people directory (40 starting records per page).
Switch to Companies or search by name; choosing a result shows its direct
connections and contact summary. The full market map and two-hop expansion
are explicit actions. Advanced market filters, map settings, contact evidence,
unverified email hypotheses, professional roles, relationship history and manual
connection actions are collapsed until requested. Search remains global; market
filters affect the directory and overview seeds, not a selected person's
documented neighborhood. Closing the inspector restores the full map width.
The existing graph endpoints, access checks, evidence labels and private import
contract remain unchanged.
