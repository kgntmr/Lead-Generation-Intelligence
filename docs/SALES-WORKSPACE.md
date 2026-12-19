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
