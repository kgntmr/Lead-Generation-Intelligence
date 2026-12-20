# Private sales sync over Google Drive
The Library archive is the research authoring and backup copy; PostgreSQL holds its exact immutable version plus queryable graph and sales projections. This optional, outbound-only cron
worker has no inbound HTTP endpoint, public domain, or public database access.
Its Google service account has Viewer access to exactly one owner-private
transfer folder, not the user's general Drive. Never share the folder publicly,
commit credentials, graph data, or transfer files, or grant Railway Drive editor.

## Full graph mode (after migration 0018)
Set KLI_DRIVE_FULL_GRAPH_REQUIRED=1 only on the matching importer release.
Upload the verified original Library ZIP under
`kli-market-v<VERSION>-<EXACT_ARCHIVE_SHA256>.zip` to the same explicitly
authorized private folder. The importer validates format, version, original
bytes, SQLite integrity and checksum, then derives the sales subset locally.
Both are committed in the same transaction, including live suppressions.
A same-version compact receipt can be backfilled; stale/conflicting versions
are rejected. The archive is insert-only by the importer and unreadable by
the sales API; indexed research rows are owner-only. No contact data in logs.
Keep the compact-mode flow below until migration and rollback verification
pass. After activation, new compact-only uploads do not advance the graph.
Verify receipt version, digest and graph counts; upload is not import success.
For rollout, pause the cron, back up PostgreSQL, apply migration with the
bootstrap role, deploy the matching API/worker, configure full graph mode,
run KLI_DRIVE_DB_VERIFY_ONLY=1 (rollback), then enable apply and verify receipt.
Do not downgrade by deleting research tables.

## Client (each substantial saved Library version)
Use the installed skill's copy of sales_drive_bundle.py, or
`python -m lead_engine.sales_drive_bundle ARCHIVE VERSION PRIVATE_OUTPUT_DIR`.
Confirm the original Library ID/version and checksum first. The bundle preserves
the existing importer's observed-evidence selection and exclusion context; it
omits predictions, journals, unrelated relationship/claim rows and non-import
segment fields. The name binds the Library version, original SHA-256 and exact
transfer SHA-256. Upload it only into the configured private transfer folder.
Verify returned Drive metadata, size, parent and SHA-256. The file is immutable;
retry only after comparing metadata. An uploaded file is not an applied import.
Retain the latest authoritative version; clean old transfer copies in a separate
owner-approved retention operation.

## One-time operator setup
1. Enable Google Drive API in a Google Cloud project, create a dedicated service
   account, give it no Google Cloud project roles, generate its JSON key, and
   share the private transfer folder with that service account email as Viewer.
   Enter the JSON directly in the new Railway service's sealed/private variables
   as KLI_DRIVE_SERVICE_ACCOUNT_JSON. Do not paste it into chat or Git.
2. Run the existing image on a new private Railway cron service with command
   `python -m lead_engine.sales_drive_sync`. Set KLI_DRIVE_FOLDER_ID and leave
   KLI_DRIVE_PROBE_ONLY=1 (the default). Verify the harmless connection probe.
   No database access is required for this stage. Set KLI_DRIVE_PROBE_ONLY=0 to dry-run
   an uploaded real bundle; no DB writes occur unless KLI_DRIVE_APPLY_ENABLED=1.
3. Only after test/CI and owner authorization, run
   `python -m lead_engine.sales_drive_provision` as the existing migration
   operator (KW_MIGRATION_DATABASE_URL), with a distinct private 32+ character
   KLI_DRIVE_IMPORT_DB_PASSWORD. Set KLI_DRIVE_IMPORT_DATABASE_URL on the
   cron service to the new restricted login, via private PostgreSQL DNS.
   Never store the migration administrator credential on the cron service.
   Verify the new role and revocations under PostgreSQL before enabling writes.
4. Only when the owner confirms the authoritative suppression feeds are the
   graph, live KLI suppressions and sales blocks, configure
   KLI_DRIVE_SUPPRESSION_SCOPE=graph+railway_kli+sales_blocks.
   Set KW_SALES_IMPORT_APPROVED=1 and KLI_DRIVE_APPLY_ENABLED=1, and set
   KLI_DRIVE_PROBE_ONLY=0. Run the service and verify sales_imports version,
   original digest, receipt counts and reconciliation date; compare live active
   records. The existing importer preserves assignments, resets approvals for
   changed evidence, and blocks suppression. Unknown live suppression IDs
   fail closed until an operator establishes their mapping.
5. Schedule the cron (for example 15 minutes after the daily research period).
   Each run selects the newest unambiguous immutable transfer, and imports
   transactionally using the canonical Library digest. Identical versions are
   idempotent and refresh suppression reconciliation. Stale/conflicting versions
   are refused. Only aggregate status and digests are logged. On failure retain
   the master and report the last verified receipt. Stop cron or disable writes
   to pause sync; never roll back by importing an older snapshot without a
   separately reviewed correction. No outreach or approval of sales records.
