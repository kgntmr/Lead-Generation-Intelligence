# Frozen A1–A7 company-research upgrade

Stacked on the completed Research Studio implementation, not a reopening of
P0–P7 or the original KLI programme. Explicit opt-in owner-only
`KW_STUDIO_ADAPTIVE_ENABLED=1` plus current web approval and explicitly priced
provider. No production activation is part of this PR.

| Item | Implementation |
|---|---|
| A1 | Existing approved graph-linked company pages, PDF sandbox and directory/publisher routes; no new search provider or arbitrary URLs. |
| A2 | First page fetched deterministically; model can choose a numbered permissible linked page or stop after each result. Prior types and observed numeric bounds feed the next action. |
| A3 | Portable versioned company-only prompt: resolve employee/revenue gaps, then ERP evidence, avoid weak/repeated methods, abstain when no good approved action. |
| A4 | Existing exact company, historical/source context, conflict flags and owner supplemental review preserved; model cannot create facts. |
| A5 | Existing graph bounds and reviewed overlays, previous company source-type yield and shared rotation/cooldown across deterministic and adaptive runs. |
| A6 | Existing 3 companies, 18 network requests, 120s acquisition, max 3 linked pages per company and 10 runs/24h remain. At most 3 model calls/run, total conservative configured reservation <= existing provider max_cost. Failed/invalid/over-budget/deadline decisions stop further linked-page research; no retry. Revalidate provider, graph, source approval, suppression on fetch and action. |
| A7 | Private exact-evidence comparison for 50 identical opaque company cases against independently adjudicated labels; real-world acceptance remains pending until actual research runs and labels are provided. |

Existing source directories continue to run under their existing deterministic
rules, independently of model link selection. The model sees only numeric
company bounds, fixed type labels, aggregate source-method yields and numbered
options. No names, URLs, source text, personal data or raw graph content sent;
the deterministic executor maps the selected number to a previously approved
link. No new contact discovery, probes, outreach, graph writes or production
configuration changes. Existing MCP tools retain their prior scope; adaptive
research is explicitly selected in the owner UI.

Privately freeze the 50-case cohort and both outputs before adjudication.
Plan multiple authorized runs within current limits; do not raise caps. Use
`adaptive-compare labels.json first.json second.json review.json` in the
existing portable Studio command. Each report has model, effort, cases,
elapsed_ms and estimated_cost (null if unavailable). Labels have adjudicator
and cases. All cases contain candidate (opaque C01–C99) and facts; each fact
has field, value, public source URL and SHA-256. Supported values are employee
and EUR revenue closed bounds, existing ERP products, and parent/subsidiary
links to opaque company codes. Unknowns are empty fact lists. Exact agreement
requires claim plus provenance; unmatched submissions need independent review,
not automatic false labels. No automatic creation of ground truth.

## Frozen R1–R9 follow-up (adaptive-company-v2)

The adaptive mode now receives the selected public company name, employer
website, sector, existing employee/revenue bounds, gaps, aggregated past
source yields, and bounded company-only statements from acquired pages. The
model's current versioned system prompt is `studio_investigation.RESEARCH_PROMPT`.
It can choose a numbered approved page, generate a company-name query using
a restricted commercial vocabulary, identify candidate passage IDs/fields,
or stop. It cannot provide factual values or arbitrary URLs. The executor
independently parses explicit, scoped literals and maintains SHA-256/source
provenance, unknown-period context, conflicts and owner review. Deterministic
first-party structured evidence and document sandbox remain available.
No source text, search snippets, personal details or model responses are
persisted. Unknown and historical evidence cannot fill current graph bounds.

Optional existing approval fields: `search_provider: "mwmbl"` and
`publishers: ["https://publisher.example/case-studies"]`. The latter requires
explicit non-root publisher path prefixes; discovery does not grant acquisition
authority. Search requires the existing shared private `KW_KLI_QUOTA_PATH`;
no quota store means no search. Search consumes the same network budget as
page acquisition. External source text is only used when the company is
explicitly named, and source scope is checked again after retrieval. The
existing search provider daily/monthly cooldown and limits are unchanged.
The existing 3/18/120/3 caps, priced provider reservation and owner gates remain;
calls are reserved across companies and deterministic approved links can be
used when a model decision is unavailable. The 50-case acceptance scorer
remains unchanged. The separate 20-case pilot must be rerun and independently
reviewed before any claim of improved coverage or production readiness.
