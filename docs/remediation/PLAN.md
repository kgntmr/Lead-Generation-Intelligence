# v0.5 adversarial remediation execution plan

Baseline: e4958f5c90893eebdba790ca92a56fde2cd8d738 (PR 1). The independent package is authoritative. Its 26 checks initially reproduce 16 passes and 10 failures. Do not equate synthetic fixtures with independently validated real lead accuracy. No deployment, production migration, provider purchase or external contact processing is authorized by this wave.

| Cluster | Findings / requirements | Root cause | Changes and objective regression |
|---|---|---|---|
| A | AUD-005/006/009; R21/R35/R40/R69 | floored age, perpetual verification key, fallback bypass of source gate | Exact timedeltas; expired receipt successor under same budget lock; narrow database authorization of fallback; expiry, revocation and receipt tests. Broader restore and graph review remains required. |
| B | AUD-010/015; R12/R16 | MAC validates authenticity not uniqueness; exceptions discarded | Persistent atomic command receipt; explicit stage error ledger; restart, replay, and fault tests. Preserve leases and approved-source bounds. |
| C | AUD-008/011; R07/R08/R27/R28 | request schema and matching disconnected from controls | typed criteria and UI, conservative compound title match, pinned imported labels selectable as custom exact roles. Imported broad occupation codes never automatically promote senior roles. |
| D | R19-R37/R41/R42/R56 | existing scoped extraction/projection, insufficient live proof | preserve published/inferred distinction, validate narrowed acquisition fields and contact channel review; live approved-source and verification gates remain. |
| E | AUD-007/014/016; R14/R37/R43/R44/R60 | saved scope lost, UI stops at account completion, missing MCP | propagate selected person ID; bounded UI status polling; labeled fallback; authenticated thin MCP sharing same route services. Watch change monitoring and real client acceptance require further evidence. |
| F | AUD-003/004/012/013; R48/R49-R56 | one API exception aborts cohort; historical columns treated as independent proof | durable account checkpoints, bounded retries and denominator-preserving failures; all 20 fields, input-derived flags; no unadjudicated positive credit; original hash gate. Independent receipt and truth adjudication remains separate. |
| G | AUD-001/002/017; R57/R58/R61-R68/R73 | staged stale revision and no running system; mutable CI refs and import-only smoke | migration 0011 and restricted grants; verified immutable action refs; execute offline release-image smoke and record build hashes. Full lock, vulnerability scan, external credentials and owner deployment remain gates. |

Dependencies: stabilize persistence/security before contact worker and request changes; reuse shared auth and request lifecycle in UI/MCP; freeze input and output contracts before benchmark evaluation. Validate the integrated candidate in one PR. Keep original reference labels and actual contacts outside Git. Source approvals remain mandatory.

No final release readiness assertion until exact-head CI and independent regression evidence support it. Any remaining failed or unexecuted mandatory pre-deployment gate must remain in the register, not be silently waived.
