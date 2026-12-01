# Production release runbook

## Release boundary

This repository supports a private company-only pilot. A green synthetic pipeline and a tested container build do not establish live production readiness. No named contact collection, independent provider calls, source activation, paid spend or public deployment is enabled by default. Keep the existing KomodoWorks infrastructure isolated from this new service.

### Before applying Railway staging

1. Confirm the hosting budget, region, account access and data-processing arrangements. The PostgreSQL volume and every service must be in the same approved EU region. Do not start services if staging still lists mismatched regions. Never attach a public TCP database proxy or expose Keycloak management ports.
2. Provision PostgreSQL 17 with pgvector and persistent storage. Set a generated strong administrator password in Railway's secret manager. Configure independent encrypted backup storage, archive WAL and set a reviewed retention policy. The CI recovery drills use disposable synthetic data; separately prove production RPO/RTO and restore.
3. Run Alembic upgrade head with the administrator/migration DSN as a separate task, not API startup. Run deploy/provision_roles.py with KW_MIGRATION_DATABASE_URL, KW_API_DB_PASSWORD and KW_WORKER_DB_PASSWORD injected privately. Use distinct generated secrets. The API gets only the restricted kw_api_login DSN; the worker gets only kw_worker_login. Do not give the app migration credentials. The API preflight rejects privileged roles, missing migrations and disabled RLS.
4. Configure Keycloak in production mode on a persistent database with its own credentials. Provision named users, require MFA, disable open registration/direct grants, set an exact HTTPS callback, PKCE S256, basic client scope (including sub), access token audience matching client ID, and explicit kw-* roles. Keep identity-provider admin access private. Set KW_OIDC_ISSUER, KW_OIDC_CLIENT_ID, KW_OIDC_CLIENT_SECRET and KW_OIDC_REDIRECT_URI through Railway's secret manager. The synthetic CI realm is never a production configuration.
5. API runtime: KW_REQUIRE_PRODUCTION_AUTH=1; KW_DATABASE_URL is the restricted API DSN; no access logging, one replica (in-memory BFF sessions). Bind port 8000, health path /ready. Keep private until authentication, database permissions, rate controls and TLS are tested. Do not allow the old bearer development mode in production.
6. Connect only the tested commit or immutable image; do not follow a mutable feature branch. Confirm the release artifact, migration version, startup health, authenticated browser smoke test, forbidden role and logout. If a deployment fails, do not disable auth or grant admin privileges to make it work.
7. Perform full original-CRO PostgreSQL regression in a private disposable database via scripts/full_cro_regression.py. Import only reviewed approved live company sources, validate two actual refresh cycles and data lineage, review financial scope, record the independent sample. No real data in public Actions artifacts or repo.
8. Keep semantic models off until reviewed pinned local models, private relevance labels and actual model comparisons pass. Exact hybrid retrieval is the safe baseline; HNSW is not certified for production performance.
9. Keep ZeroBounce EU disabled until provider contract/DPA, controlled labels, credential and positive budget are approved and its actual responses are independently tested. Never send test messages to prospects.
10. Publish a gate report with commit, actual deployment IDs, live source receipt hashes, model/data hashes, recovery drill evidence, cost ceiling and owner acceptance. If any mandatory gate is blocked, do not claim production ready.

## Recovery

Revoke source activation and stop all workers before a recovery. Restore to a new isolated database, not on top of current data. Validate schema, role grants, record counts, source hashes and point-in-time target. Replay all later suppression/deletion ledger entries before the API can serve or acquisition can restart. Verify no suppressed documents are searchable. Do not enable external verification until the spend/request ledger is reconciled. Record actual data loss and recovery times. Promote only after review. Preserve the old instance for a controlled rollback until retention policy permits removal.

CI tests encrypted logical restore and a named PostgreSQL WAL recovery target with a synthetic post-target suppression replay. It does not configure independent encrypted production WAL storage or prove a hosting provider's recovery capability.

## Operator gates

No service is deemed live based on its staged Railway configuration. Actual status, region, volume, private connectivity, identity-provider login and backup restore must be inspected after activation. Release gates remain in READINESS-GATES.md. All sources and costs retain separate approvals.
