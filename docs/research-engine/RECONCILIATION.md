# W01–W12 repository reconciliation

Recorded before implementation, 2026-12-21. Verified directly from code and
the isolated Railway benchmark logs, not from earlier summaries.

## Repository state

| Item | Verified state |
|---|---|
| PR #26 | Open draft, head `wave/adaptive-company-research` = `d151a14758c7d920f4ae6e0d2bb5738e661ee8d3`, base `wave/research-studio` (PR #25, open). Not merged. |
| Ancestry | `main` (69045ef) → PR #25 (9 commits) → PR #26 (2 commits). Nothing on `main` after the merge base. |
| Work branch | This session may push only `claude/loving-turing-78yrj5`, so the wave is one successor PR from that branch with base `wave/adaptive-company-research`: it continues PR #26 as a stacked PR. |
| Tests | 451 unit tests pass at `d151a14` (`pytest -m 'not e2e and not perf and not postgres'`). |
| Benchmark env | Railway project `7dc5d66c…` "KLI Adaptive 20 Company Pilot", environment `benchmark` (`3164a1a8…`), service `deepseek-v4-pro-one-shot` (`1ee0ab67…`): pinned to `d151a14`, no domain, no TCP proxy, no volume, no database variables. Cohort and runner are in service variables (values not readable through the connector). The R1–R9 receipts are in that deployment's structured logs: 20 cases, 21 model calls, 330 s, effort "provider default", every model attempt `invalid_or_unavailable` after about 12.3 s. |
| Original skill | Present unchanged in the plugin cache (`kli-market/skills/kli-market`: SKILL.md, references/research.md, scripts). Read, not modified. PR #17 is a separate, still-open packaging of that skill; it is left untouched. |
| Private artefacts | `KLI-20-*.json/.csv/.md` were not supplied to this session; the cohort exists only as the Railway service variable `KLI_PILOT_COHORT` plus `KLI_PILOT_COHORT_SHA`. |

## Traced request path (adaptive_web, R1–R9)

`sales_studio.run` → `complete` → `studio_web.WebRun.company` → (home page
fetch) → `studio_investigation.contextual_passages` → `studio_adaptive.Planner.investigate`
→ `studio_investigation.validate_decision` → open, search or stop.

Where information is lost (confirmed in code):

| Limitation | Precise cause | Effect |
|---|---|---|
| 12 s model timeout | `Planner._request`: `remaining=min(12,…)` | Reasoning responses time out. The R1–R9 logs show 12.30 s on every failure. |
| 8 KB response cap | `Planner._request`: `len(raw)>8192` raises | A reasoning model's `reasoning_content` alone exceeds 8 KB, so even timely answers fail. |
| Output tokens ≤ 1,200 | `studio_model.providers` rejects `max_output_tokens>1200` | Reasoning tokens exhaust the allowance before the JSON answer. |
| Three model calls per batch | `studio_adaptive.MAX_CALLS=3` across three companies | About one decision per company. |
| Three pages per company, 18 requests and 120 s per run | `WebRun.company: while len(seen)<3`; `MAX_FETCHES=18`; the 120 s deadline | Homepage plus two links. |
| Restricted search vocabulary | `TERMS` whitelist in `validate_decision`; the query must start with the exact name | Queries cannot express the gap ("financial statements", "Enterprise Ireland", "filetype:pdf"). |
| Restricted URL discovery | `studio_investigation.allowed`: same origin plus `RELEVANT` path regex, or an explicit publisher prefix | Every independent source a search finds is discarded, which is why the three searches returned 0 eligible locators. |
| Single weak search provider | Only `mwmbl` is wired into the adaptive loop | Small index with poor Irish SME coverage. Parallel and You keyless adapters exist but are unused. |
| Strict pre-model filtering | `contextual_passages` requires a regex match, a sentence starting with the company name or "we/our", and rejects `SCOPE` words ("approximately", "over", "site", "across"…), conjunctions and any role word | "Our workforce has grown to 85" and "The factory supports approximately 70 jobs" never reach the model. |
| Literal-only validation | `validate_passage` accepts one exact integer only | Ranges, lower bounds and periods are lost. |
| No approved external publishers | `KW_STUDIO_WEB_APPROVAL.publishers` empty in the benchmark | No independent sources. |
| PDF service absent | `KW_STUDIO_PDF_*` not set on the benchmark service; the service returns regex facts only, not text | No document research. |
| Insufficient working memory | The prompt carries counts, six passages and numbered options; no history of queries, observations or reasons | No continuity between decisions. |
| Incomplete diagnostics | Every failure is collapsed into `invalid_or_unavailable` | Timeout, HTTP, size and contract failures are indistinguishable. |
| Condensed instructions | `RESEARCH_PROMPT` is one paragraph | Most of the KLI-market method is absent. |
| Model failure treated as stop | `investigate` returns `None` and the loop falls back to deterministic pops; there is no termination reason | A provider failure looks like completed research. |

## Classification

| Req | Classification | Basis |
|---|---|---|
| W01 discipline | Missing | No research AGENTS.md; `studio_discipline` is a six-case fit rubric. |
| W02 portable skill | Missing (original available) | The original skill is readable; no runtime port exists. |
| W03 system prompt | Existing but defective | `RESEARCH_PROMPT` is condensed and exposes no tool contracts or state. |
| W04 iterative loop | Existing but defective | Three calls per batch, numbered choice only, failure equals stop. |
| W05 web discovery | Existing but disconnected | `search_sources.Sources` (Parallel, You, Mwmbl) and quota exist; only Mwmbl is wired, and results are filtered out. |
| W06 deep exploration | Existing but defective | Robots, pinning and pacing exist; depth is three pages and paths are regex-gated. |
| W07 extraction | Existing but defective | Regex-first passage filter; `document_sandbox` exists but is disconnected from the loop. |
| W08 validation | Existing but defective | Literal integers only; no bounds, period or scope semantics. |
| W09 memory | Missing | No working memory, journal or checkpoint. Studio run records and the review overlay exist. |
| W10 resources | Existing but defective | Priced reservation exists; limits are hardcoded far below the proposal. |
| W11 graph prep | Existing and sufficient (review overlay), missing (journal, net gain, method effectiveness) | `studio_evidence` review, `apply_missing`, `method_yields` exist. |
| W12 acceptance | Blocked by external configuration | Needs a model credential, verified pricing, search reachability and a document parser in the isolated environment. |

## Reuse

Existing components reused: `acquisition.fetch` (pinned public HTTPS, size and
redirect limits), `site_resolution.get_page`, `robots_rules`, `SiteRobots`,
`Approval`, `Budget`, `discovery_scope.clean_url`, `search_sources.Sources`
(Parallel, You and Mwmbl keyless adapters), `search_manager.Budget` (quota,
pacing, cooldown), `document_sandbox.parse_document`, `studio_pdf` (private
parser service), `studio_model.providers` (provider abstraction),
`studio_web.configured` (source approval), `sales_studio` (owner-only run
records, review and overlay). No new provider, paid source, UI or graph.
