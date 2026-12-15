# Native mailbox evidence (draft, separate from D2)

The existing lead-engine already learns reviewed company-specific patterns, checks DNS/MX, and supports a budgeted independent ZeroBounce EU verifier. This additive module does not change those paths, approval gates, exports, deployment, or the cold-start programme.

## What is supported
- Exact-address HMAC-SHA256 directory receipts from separately authorised domain administrators, with a domain-specific key provisioned by the operator out of band. Receipt version 1 includes receipt_id, issuer_domain, address, status (present/absent/unknown), catch_all (yes/no/unknown), checked_at and expires_at. The signature is lowercase hex over canonical ASCII JSON of those fields plus version, excluding signature, sorted keys and compact separators. Maximum receipt validity is 24 hours.
- Classification of authenticated, exactly message-ID and recipient-correlated DSN/reply observations supplied by a trusted adapter. A missing bounce is unknown. A generic policy rejection is not an invalid mailbox. Even reported delivery or a direct reply is not proof of personal identity or future delivery.
- The evidence classifiers perform no network operations or paid calls, return no raw address, and never submit messages.
- An isolated, disabled-by-default operator diagnostic supports one exact recipient on a receiving server whose operator has explicitly authorised the check. It requires certificate-verified STARTTLS, performs one transaction without DATA, and classifies SMTP responses conservatively. It is not connected to production lead discovery, pattern generation, exports, or outreach. Acceptance remains unconfirmed; catch-all status and deliverability remain unknown. There is no MX discovery, batch mode, retry loop, or live third-party testing. The receiving operator's permission must be independently established; a configuration reference is not proof of consent.

## Operational boundary
No HTTP route, trusted live Outlook/DSN adapter, key provisioning, database receipt integration, or production activation is supplied in this PR. Do not feed untrusted user input into the trusted delivery observation interface. Do not promote results to provider_reports_valid, or override D2. Only a domain authority can issue reliable directory evidence; this approach cannot independently validate uncooperative third-party mailboxes. The exact-address format is a deliberately conservative ASCII subset. Do not use any result as a marketing-send authorization.

Before any future live integration, independently approve the trust source, legal basis, key management and revocation, retention and suppression controls, authenticated ingestion, and exact evidence-to-export semantics. Assess live controlled fixtures and preserve existing D2 independent-verification behavior. The draft is deliberately independently mergeable and requires no production or paid resources.

## Local verification
From repository root: `PYTHONPATH=src python -m pytest -q tests/test_native_mailbox.py tests/test_controlled_smtp.py`.

The SMTP protocol test uses a real loopback fixture server; the TLS interlock and failure classification use mocked sessions. Live Railway connectivity and production integration remain unverified. No messages are submitted by the test.
