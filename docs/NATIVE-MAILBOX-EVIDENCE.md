# Native mailbox evidence (draft, separate from D2)

The existing lead-engine already learns reviewed company-specific patterns, checks DNS/MX, and supports a budgeted independent ZeroBounce EU verifier. This additive module does not change those paths, approval gates, exports, deployment, or the cold-start programme.

## What is supported
- Exact-address HMAC-SHA256 directory receipts from separately authorised domain administrators, with a domain-specific key provisioned by the operator out of band. Receipt version 1 includes receipt_id, issuer_domain, address, status (present/absent/unknown), catch_all (yes/no/unknown), checked_at and expires_at. The signature is lowercase hex over canonical ASCII JSON of those fields plus version, excluding signature, sorted keys and compact separators. Maximum receipt validity is 24 hours.
- Classification of authenticated, exactly message-ID and recipient-correlated DSN/reply observations supplied by a trusted adapter. A missing bounce is unknown. A generic policy rejection is not an invalid mailbox. Even reported delivery or a direct reply is not proof of personal identity or future delivery.
- The evidence classifiers perform no network operations or paid calls, return no raw address, and never submit messages.
- An isolated, disabled-by-default operator diagnostic supports one exact recipient on a receiving server whose operator has explicitly authorised the check. It requires certificate-verified STARTTLS, performs one transaction without DATA, and classifies SMTP responses conservatively. It is not connected to production lead discovery, pattern generation, exports, or outreach. Acceptance remains unconfirmed; catch-all status and deliverability remain unknown. There is no MX discovery, batch mode, retry loop, or live third-party testing. The receiving operator's permission must be independently established; a configuration reference is not proof of consent.

## Operational boundary
A standalone authenticated directory-receipt HTTP endpoint and a private persistent quota/replay database are included. No trusted live Outlook/DSN adapter, domain-authority key provisioning, existing KLI graph integration, or production activation is supplied in this PR. Do not feed untrusted user input into the trusted delivery observation interface. Do not promote results to provider_reports_valid, or override D2. Only a domain authority can issue reliable directory evidence; this approach cannot independently validate uncooperative third-party mailboxes. The exact-address format is a deliberately conservative ASCII subset. Do not use any result as a marketing-send authorization.

Before any future live integration, independently approve the trust source, legal basis, key management and revocation, retention and suppression controls, authenticated ingestion, and exact evidence-to-export semantics. Assess live controlled fixtures and preserve existing D2 independent-verification behavior. The draft is deliberately independently mergeable and requires no production or paid resources.

## Local verification
From repository root: `PYTHONPATH=src python -m pytest -q tests/test_native_mailbox.py tests/test_controlled_smtp.py tests/test_native_mailbox_api.py`.

The SMTP protocol test uses a real loopback fixture server; the TLS interlock and failure classification use mocked sessions. Live Railway connectivity and production integration remain unverified. No messages are submitted by the test.

## Private API release candidate

The standalone factory is `lead_engine.native_mailbox_api:create_app`. It must be operated as one private service with a persistent SQLite volume and no public domain. Use the approved KLI Python runtime/image with the web extra, and set the service start command to `uvicorn lead_engine.native_mailbox_api:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log`. Require encrypted transport from the authorised caller; do not expose the HTTP listener directly to the internet. Configure the health endpoint at /health. No modifications to existing lead services, database grants or production routes are needed.

Private settings (never commit, log or return their values):
- KW_NATIVE_API_TOKEN: independently generated 32-byte random secret in lowercase hex.
- KW_NATIVE_STORAGE_KEY: distinct 32-byte random secret in lowercase hex.
- KW_NATIVE_DIRECTORY_KEYS: JSON mapping canonical issuer domains to distinct 32-byte hex HMAC keys provisioned through independently verified receiving-domain operators. Never generate an artificial key for an unrelated domain or accept a key in a request.
- KW_NATIVE_DB_PATH: absolute persistent database path on a private mounted volume, owned by the service user; database permissions 0600.

The API fails startup without trust configuration. POST /v1/directory-receipts/verify requires a bearer token, a JSON object with address and a signed receipt. A successful response reports directory evidence, not identity, consent, or delivery. The database retains keyed digests, receipt expiry and daily usage only; expired records are pruned on authenticated requests. Replay with a changed receipt is rejected during its recorded validity. Use a single private persistent volume, one service replica and stable storage key; rotation of trust keys requires a restart. No live SMTP or external provider is accessible from this endpoint.

Acceptance: 58 focused offline tests passed locally, including real local SMTP exchange and API/SQLite persistence. Full CI, approved image build, private TLS path, persistent volume, real domain-authority onboarding and live acceptance are still required. Do not deploy a nonfunctional instance with placeholder trust keys. The service cannot independently discover or verify guessed third-party prospect addresses. Existing approved independent provider integration remains the route for eligible third-party mailboxes.
