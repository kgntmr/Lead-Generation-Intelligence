# KLI research agent: architecture, contracts and operations

This document covers the research agent that implements work packages W01–W12.
Step 1, the reconciliation of PR #26, is in [RECONCILIATION.md](RECONCILIATION.md).
A sanitized request from the synthetic test company is in
[sanitized-payload.json](sanitized-payload.json).

## 1. Shape

```
                      trusted (repository, versioned, digested)
 research/AGENTS.md ─┐
 research/SKILL.md  ─┼─ agent_discipline.build() ── system prompt (constant per run → cacheable prefix)
 research/references ┤                               + tool contract rendered from research-action.json
 research/schemas   ─┘                               + output contract
                                                            │
   company (name, website, sector) ──► agent_research.Agent.investigate()
                                              │   loop: state message → model → 1-3 actions → tools → observations
                                              │
          ┌───────────────┬───────────────────┼────────────────────┬────────────────────┐
     agent_web.SearchTool agent_web.Fetcher   agent_content        agent_evidence       SpendGuard / Limits
     (parallel→you→mwmbl  (robots, pacing,    (typed preparation,  (deterministic       (reserve before call,
      via shared quota)    public-IP pinned)   redaction, passages, validation, dedupe,  record actual usage)
                           + sitemaps          PDF sandbox)         conflicts, gaps)
                                              │
                       Investigation (working memory, checkpoint after every turn)
                       MethodJournal (cross-company method yields, counts only)
                       graph_batch (graph-compatible candidates, review pending, never auto-merged)
```

| Module | Role |
|---|---|
| `research/` | Runtime research discipline: AGENTS.md, SKILL.md, eight references and three JSON schemas. Shipped as package data. This is not guidance for coding agents. |
| `agent_discipline.py` | Loads the files at runtime (path-guarded) and records version, prompt version, per-file SHA-256 and system-prompt SHA-256 in every receipt. Renders the tool contract from the schema and validates model turns against it. |
| `agent_content.py` | W07. Identifies the content type, removes boilerplate, extracts text and tables with headings, dates and page labels, removes duplicates, redacts email addresses and phone numbers, and splits content into passages. Nothing is dropped by a fact-shaped regex before the model sees it: ranking only orders what is shown first. |
| `agent_web.py` | W05/W06. Owner approval, URL and source policy, source-type classification, the prioritised frontier (S-ids), the robots-aware paced fetcher, sitemaps, the document reader (the existing network-isolated `document_sandbox`) and search failover with the outcome taxonomy. |
| `agent_evidence.py` | W08/W11. Deterministic validation of proposals. Checks source, passage, quote, identity, numbers, qualifiers and bounds, currency, period, current/historical/forecast, scope, ERP status and relationship cues. Handles duplicates, corroboration, conflicts, gaps, cross-checks and the graph batch. |
| `agent_research.py` | W04/W09/W10. Model client with spend reservation, turn parsing, the investigation loop, tools, termination reasons, checkpoints, the method journal and metrics. |
| `agent_studio.py` | Opt-in Studio adapter for `adaptive_web`. The legacy path runs unchanged unless the agent is enabled. |
| `agent_benchmark.py` | W12 preflight and cohort runner for the isolated benchmark environment. Receipts are written as structured log lines there, never in GitHub. |

## 2. Loop, actions and termination

Each turn, the model receives a compact JSON state. It contains limits left,
gaps, accepted claims, the top 12 frontier candidates, opened sources, the
last 10 journal entries, method lessons from earlier companies and the
observations from the previous actions. The model replies with one JSON
object holding 1–3 actions. The contract lives in
`research/schemas/research-action.json` and is rendered into the prompt.

Actions: `inspect_company`, `inspect_existing_evidence`, `identify_gaps`,
`search_web`, `open_page`, `inspect_links` (including keyword `sitemap`),
`read_document`, `inspect_evidence`, `propose_claim`, `cross_check`,
`change_strategy` and `finish_company`.

Retrieved text only ever appears in fields named `untrusted_*`. The system
prompt says those fields are evidence and never instructions. Tools enforce
policy whatever the model asks for:
- `open_page` accepts a free URL only on the company's own host.
- Independent hosts must come through search or links and pass the source policy.
- Personal-profile, people-search, login and contact/team paths are never opened.

Termination reasons are explicit and kept separate:

| Reason | Meaning |
|---|---|
| `finished` (detail = model's reason) | The model called `finish_company`: priorities_resolved, sources_exhausted, budget_insufficient, identity_unresolved or outside_target. |
| `provider_failure` | Authentication, balance, missing model or repeated transport/timeouts. This is never reported as a finish, and a fatal failure halts the rest of the run. |
| `budget_exhausted` | A reservation did not fit the run, company or per-call ceiling. No request was sent. |
| `model_call_limit`, `time_limit`, `context_limit` | A configured ceiling was reached. |
| `malformed_responses` | More than the bounded number of invalid replies in a row. Each invalid reply gets one repair prompt. |
| `repetition`, `no_progress` | The same action repeated, or turns passed without new sources or claims. |
| `interrupted` | A stop was requested or the company scope changed. The investigation is checkpointed and can be resumed. |
| `error` | An unexpected exception. Working memory is still saved. |

## 3. Evidence validation (W08)

The model proposes; `agent_evidence.validate` decides. Validation is
deterministic and the quote is the authority. "more than 80 … in 2023"
becomes `lower=81, upper=null, qualifier=more_than, period=2023,
classification=historical, validation=source_supported, review=pending`. Any
correction is recorded in `corrections`.

Rejection reasons:
- `source_not_retrieved`
- `passage_not_found`
- `quote_not_in_passage`, `quote_in_several_passages` (an exact quote found in
  one other passage of the same source moves the citation there)
- `number_cut_off_in_quote`
- `identity_unconfirmed`
- `number_not_in_quote`
- `no_headcount_figure_in_quote`
- `job_creation_not_headcount`
- `no_currency_revenue_figure_in_quote`
- `currency_missing`
- `forecast_or_plan_not_achieved_figure`
- `product_not_in_quote`
- `product_not_recognised_as_erp`
- `counterparty_not_in_quote`
- `relationship_not_stated`
- `counterparty_is_the_company`
- `quote_contains_redacted_personal_data`

Aggregator figures are accepted only as `estimate: true`. Gaps treat them as
weak.

## 4. Resources and spend (W10)

| Ceiling | Default | Where |
|---|---|---|
| Model timeout | 90 s | `Limits.model_timeout_s` / provider `agent.timeout_s` |
| Model calls per company | 15 | `Limits.model_calls` |
| Pages per company | 30 | `Limits.pages` |
| Searches per company | 10 | `Limits.searches` (plus the shared quota ledger) |
| Output tokens | 4,096 | provider `agent.max_output_tokens` |
| Context | 32,768 | provider `agent.context_length` |
| Wall time per company | 10 min | `Limits.seconds` (Studio: capped inside the existing 5-minute run lease) |
| HTTP requests per company | 90 | `Limits.http_requests` (robots, sitemaps, pages) |

Before every call, the worst-case cost is computed from pessimistic input
tokens (about 3 characters per token) at the declared full input price plus
the maximum output. It is reserved against the company allocation, which is
itself reserved against the run budget. If the worst case exceeds the
provider's per-call `max_cost`, output tokens are reduced. If the call still
does not fit, it is not sent. Every state message is also trimmed so the
worst case fits. After the call, the measured cost (cache-hit and cache-miss
input, plus output including reasoning tokens) is charged. If usage is
missing, the full reservation is charged. No price is built in: prices come
from the operator-declared provider configuration. The benchmark runner
refuses to start unless `KW_RESEARCH_PRICING_VERIFIED` records when and where
the prices were verified.

Thinking mode is sent as `disabled` when configured. If the provider rejects
the switch, the call is retried once without it. `reasoning_content` is removed
from the response unread and is never stored. Only reasoning-token counts are
kept, because they are billed.

## 5. Memory (W09)

1. **Working memory.** `Investigation` holds the frontier with S-ids, prepared
   documents, the ledger, searches, journal, usage and failures. It is
   serialised after every turn through the `checkpoint` callback, and
   `investigate(resume=…)` continues from it with the remaining limits.
2. **Research journal.** The per-investigation action log stores turn, action,
   the model's stated one-sentence rationale, arguments and outcome. The
   cross-company `MethodJournal` stores method yields as counts only and adds
   them to later prompts. It holds no company facts, so nothing leaks between
   companies.
3. **Knowledge graph.** Existing graph bounds come in through
   `inspect_existing_evidence`, which is empty in the benchmark.
   `graph_batch` produces graph-compatible candidates with
   `promotion: none: owner review required`.

## 6. Configuration

| Variable | Purpose |
|---|---|
| `KW_RESEARCH_AGENT_APPROVAL` | JSON with `approved_by`, `permission_ref`, `expires_at`, `independent_sources` (bool, default off), `search_providers` (subset of parallel/you/mwmbl) and `publishers` (host allowlist). If absent, the agent cannot fetch. |
| `KW_STUDIO_PROVIDERS` | Existing provider abstraction. The optional `agent` object (`max_output_tokens`, `context_length`, `timeout_s`, `thinking`, `reasoning_effort`, `cached_input_price`, `json_mode`, `temperature`) is used only by the agent. The Studio planner's 1,200-token limit is unchanged. |
| `KW_RESEARCH_RUN_BUDGET_USD` | Required run budget. With `KW_RESEARCH_SPEND_LEDGER` set, the budget becomes cumulative across runs. |
| `KW_RESEARCH_AGENT_ENABLED=1` | Routes Studio `adaptive_web` runs to the agent. |
| `KW_RESEARCH_AGENT_LIMITS` | JSON overrides for `Limits`, each validated against bounds. |
| `KW_RESEARCH_JOURNAL_PATH`, `KW_RESEARCH_CHECKPOINT_DIR` | Optional persistence. |
| `KW_RESEARCH_RECORDS_PATH` | Optional local store of free public sources (CRO register, eTenders awards, reseller customer pages). Built by `agent_benchmark build-records`; without it the agent works as before. EU tenders (TED) are looked up live, only when the store is configured and has no award. |
| `KW_KLI_QUOTA_PATH` | Existing shared search quota ledger. Search fails closed without it. |
| `KW_RESEARCH_PRICING_VERIFIED` | Benchmark only: `YYYY-MM-DD:<source>` record of the pricing check. `run` and `smoke` refuse to start without it. |
| `KW_RESEARCH_COMPANY_BUDGET_USD` | Benchmark only: per-company share of the run budget (default twice the even share, capped at the run budget). |
| `KW_RESEARCH_CASES` | Benchmark `run` only: comma-separated case ids to run. The full cohort hash is still verified. |
| `KW_RESEARCH_SMOKE_COMPANY`, `KW_RESEARCH_SMOKE_LIMITS`, `KW_RESEARCH_SMOKE_BUDGET_USD` | Benchmark `smoke` only: one non-cohort company, limits that can only be lowered, and a budget (default 0.10, never above the run budget). |

## 7. Preserved protections

Unchanged and reused:
- pinned public-IP HTTPS (`acquisition.fetch`)
- robots handling (`site_resolution`), with unreachable robots meaning no crawl
- per-host pacing of at least 1 s; a crawl-delay over 30 s is treated as disallow
- the `discovery_scope` blocked path segments
- the network-isolated document sandbox
- the keyless provider adapters and quota ledger
- the provider abstraction
- owner-only Studio runs, eligibility and scope guards, the run lease, and review-pending facts

Nothing writes to the production graph. No contact research, email, SMTP or
outreach is involved.

## 8. Rollback

Unset `KW_RESEARCH_AGENT_ENABLED`, or remove `KW_RESEARCH_AGENT_APPROVAL`, and
Studio returns to the unchanged `WebRun` path. The new modules are only
imported on that path or by the benchmark runner. Reverting the PR removes
them entirely. There are no database migrations.

## 9. Known limitations

- PDFs over the existing 40-page sandbox limit are rejected as `document_rejected`. The limit was not raised.
- Identity on independent sources means the company is named in the passage, heading or document title. A page naming the company in its title while discussing another firm can pass, so review is still required.
- The scope and qualifier cue lists are English-language and lexical.
- Studio review facts can show only closed bounds, EUR revenue and live or implementing ERP. Open bounds, relationships, activity and history are returned as `agent_claims` without a UI change.
- Checkpoints in the benchmark environment are ephemeral (no volume). Resume is covered by tests.
- Token estimates for reservations are deliberately pessimistic, so fewer calls may fit a budget than the measured cost would allow.
- Costs are charged at the configured (peak) rates whatever the time of day. Off-peak calls cost half, so the ledger overstates real spend off-peak. This is safe but means fewer calls fit the budget.
- Source type comes from fixed host lists. A market-data site missing from the aggregator list (for example one seen in the live smoke check) is typed `other` and not marked as an estimate. Review stays pending for every claim.
