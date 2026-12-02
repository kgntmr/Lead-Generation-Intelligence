# Multi-method email intelligence implementation audit

Base: 0d59f15343f8935252513258b4e56fa7b6974e32.

| Module | Original gap | This wave |
|---|---|---|
| A | Single reviewed mail-domain assumption, exact publisher binding | Multiple reviewed mail domains; independent website claims; isolated generic-inbox domain proposal workflow; no inherited parent domain. Broad website/alias/redirect discovery still missing. |
| B | Bounded JSON-LD, HTML and text PDF only; pattern-shaped addresses | Explicit same-record work email extraction, PDF four-field records, publication dates. OCR and broader unstructured extraction missing. |
| C | Offline pattern helper, not invoked by worker | Current reviewed employee evidence, twelve conventions, Unicode/hyphen normalization, conflicting examples, origin/document deduplication, expiring receipts. |
| D | Operator-only inferred results | Bounded hypotheses from exact employer/domain and learned patterns, separate owner projection, never ordinary CSV. |
| E | No integrated reverse lookup | Exact local reverse evidence/conflict lookup. External reverse search blocked by provider/purpose approval and not implemented. |
| F | Source-scoped identities, conflict abstention | Current role/name conflict checks and exact reverse address conflicts. No automatic cross-publisher identity merge or group reconstruction. |
| G | Legacy DNS coarse unknown status | Optional bounded real domain-only resolver, status distinctions and TTL cache. Live infrastructure/provider access not verified. |
| H | Ordinal heuristic | Evidence-tier ordering and configurable explainable ranking; not calibrated probabilities. |
| I | Existing durable queue, serial publisher collection | Worker invokes enrichment; bounded parallel DNS; existing crawl budgets/cancellation. Broader parallel source orchestration and circuit breakers incomplete. |
| J | Claims/snapshots and temporal roles | Derived company patterns and aggregate run receipts, inference read-time only, invalidation and expiry. No raw inferred addresses retained. |

Validation: existing deterministic unit, actual PostgreSQL and browser suites plus new synthetic regression cases. Historical vendor comparison and independent current truth remain separate. No real contact records, reference labels or provider keys are committed. A passing contract test does not prove live discovery accuracy.
