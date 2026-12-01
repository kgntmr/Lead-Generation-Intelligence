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
