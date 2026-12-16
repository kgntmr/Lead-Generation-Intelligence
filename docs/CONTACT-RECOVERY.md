# Decision-maker research

Install the checkout with the web extra for network access. The commands below run from the project root. All outputs are private, create-only research files. Keep them outside version control. The commands do not update a lead request, mark contacts reviewed, probe inboxes or send messages.

## One company

```sh
python -m pip install -e '.[web]'
kw-find-contacts "Example Foods Ltd" example.org local/run-01.json --search --mx
```

Replace the example with the known employer and its official domain. The search flag sends up to five company-only queries to the anonymous Parallel MCP endpoint. An error stops further requests. A partial result is saved and the command exits unsuccessfully. There is no paid fallback. The optional MX flag sends the domain to Google DNS. Mail routing does not establish mailbox existence.

The private report has up to three pending contacts, ranked with finance roles first. Name-only search headings require corroboration when a profile is the sole channel. Each contact must have an individual profile reference, published work address or labelled direct office number. A search result can be stale or refer to a namesake. Confirm the current employer, title, region and channel before downstream use. The default report excludes inferred email addresses and raw search snippets. Check the search completion counts even when there are no contacts.

For offline operation, use the same command with only `--pages local/employer.json`. This file is an array of up to eight approved public employer snapshots. Each requires an HTTPS URL on the employer's domain and either HTML or a text excerpt. Use the same format to supplement live search.

```json
[
  {"url":"https://example.org/team","excerpt":"## Mary Jones\nFinance Director\nmary.jones@example.org"}
]
```

## Repeatable comparison

Keep reference answers and scoring on a separate evaluator. Never pass a reference export to the research commands. Prepare a JSON array with only two fields per company, for example `[{"company_name":"Example Foods","company_domain":"example.org"}]`.

```sh
d=local/research-01
kw-research-plan local/companies.json "$d"
kw-domain-mx "$d/domains.json" "$d/mx.json"
```

The plan produces company inputs, domains, and a query plan keyed by opaque ID. For approved, replayable evidence, put snapshots in `pages.json` keyed by ID, with each value an array in the above format. Use an empty object for no pages or for an offline MX file. The optional discovery inputs are separately collected public evidence, up to seven files per company named `discovery/<id>-0.json` through `discovery/<id>-6.json`. Each holds up to ten objects with string fields `url`, `title`, `excerpt` and optional `date`. This default plan has an optional seventh batch. An expanded plan is described below. The live command does not archive search responses. Use the same fixed evidence across parser versions.

```sh
kw-contact-recovery "$d/inputs.json" "$d/pages.json" "$d/discovery" \
    "$d/mx.json" "$d/predictions.json" --revision "$(git rev-parse HEAD)"
```

The replay records input hashes and a separate prediction receipt. Use a fresh output path for each run. Keep companies with zero results in the denominator. The replay separates observed email addresses from research hypotheses. For email scoring, take one address per ranked person before considering a second, up to three addresses total per company. Score name, role and profile together for the same person. Track work email separately by origin. Historical agreement does not confirm delivery.

For the previously reviewed contact API and spreadsheet filters see [Offline contact comparison](OFFLINE-CONTACT-COMPARISON.md).

## Expanded evidence and reusable searches

Run a bounded search with the installed web extra. Keep the index private to one operator and one research purpose. The five default live queries cover employer staff pages, finance and other leadership roles, trade directories, news, PDF results and corporate email conventions. PDF search uses text returned by the search service. The approved document worker handles full PDF extraction.

```sh
kw-find-contacts "Example Foods Ltd" example.org local/run-02.json \
  --search --mx --research --index local/research.sqlite
kw-research-plan local/companies.json local/expanded --expanded
```

The SQLite index reuses a completed report for 24 hours by default. Its key covers the employer, query plan, source snapshot content and search, mail and research options. Run without the index for a fresh search. On a hit, the search counters describe the original run. The index never stores raw search snippets. Expired entries are removed when the index opens. Keep reports and the database in a restricted location and delete them when the research purpose ends. Failed or incomplete searches do not populate the index.

The expanded offline plan allows batches 0 through 12. Batches 7 through 10 add finance profiles, trade and news references, documents, public corporate email conventions and named business contacts. Batches 11 and 12 are optional follow-ups for gaps. Collect approved evidence separately. The live command does not download the full replay corpus.

### Interpreting pending results

- The evidence score ranks people within function priority groups. It uses individual profile support, employer listings, a start date and distinct supporting publishers. Identical excerpts count once. It is an ordinal score with no probability interpretation. An old article can only lend support and cannot independently establish employment.
- The research option exposes separate email hypotheses. Named staff examples, including compact initial patterns, need two distinct employees. Public template reports can provide weaker hints. Third-party name/address matches stay in the research list. Only the employer-published field is eligible for the receipt check.
- Add `--reacher-receipts local/receipts.json` with an array of objects containing an ISO 8601 `checked_at` timestamp with timezone and the unmodified Reacher response object in `result`. The command does not call Reacher. Use trusted receipts from an authorized self-hosted instance. Parsing a file does not authenticate the issuer. Duplicate inputs or wrong domains fail. The private index is read before applying receipts, so a newer receipt can supersede an earlier one.
- Only a fresh, complete safe result, non-catch-all mailbox and positive domain routing yield `PROVIDER_REPORTED_VALID`. Invalid results suppress the address. Catch-all, inconclusive and unchecked values remain visibly distinct. No result grants outreach permission, changes the reviewed graph or verifies a predicted address.
- Reviewed-source collection in the existing worker also recognises role-first directory records and removes duplicated office numbers and labelled switchboards. The public search and research-only projections remain separate from the worker's approved evidence intake.

### External extractor comparison

The optional `--adapters DIR` argument to `kw-contact-recovery` reads frozen outputs from the two offline adapters in [the component comparison](OFFLINE-CONTACT-COMPARISON.md). Put each JSON and freeze file in its own subfolder, for example `DIR/openleads/openleads.json` and `DIR/dataforge/dataforge.json`. Both runs must use the same inputs and page digests. Both extractors must agree on employer, person, title and work address, and the original employer page must support the observation. Two parsers reading one page count as one publisher. Neither third-party runtime is bundled or activated by default.

The Reacher evaluation used upstream [backend Cargo metadata](https://github.com/reacherhq/check-if-email-exists/blob/master/backend/Cargo.toml) for version 0.11.12 and the [documented JSON contract](https://github.com/reacherhq/check-if-email-exists). The inspected backend manifest declares MIT. The README blob was `5967c528f6be025f3b1f6e4f92e08e8a310c99f1`. The current integration supports receipt interpretation only. Live deliverability, operating costs and route reliability need separate controlled measurements.

### Regression process

CI runs synthetic source, ranking, verification, cache and frozen-output checks with the normal unit suite. The private evaluation happens outside the repository. Supply a separate evaluator with the frozen predictions, the source manifest, the private row mapping, the unchanged reference, the full revision and the preceding aggregate report. Validate all hashes before scoring. Report exact person and profile, person and address, and the same person's complete record. Attribute each source category by candidate and report observed and inferred email agreement separately. Keep the previous denominator and note any difference in search evidence. No private reference files, scores tied to a person, or provider credentials belong in CI.

## Comparing five-search methods

Use the original search plan as the control. Select a different method explicitly. The function flag prioritizes a department and changes search terms. It does not exclude other decision-makers.

```sh
kw-find-contacts "Example Foods Ltd" example.org local/targeted.json \
  --search --mx --research --method targeted --function finance
```

| Method | Batches in ranking order | Purpose |
|---|---|---|
| baseline (default) | 2, 0, 1, 8, 9 | Staff, role, executive, trade/news/documents, mixed mail |
| targeted | 2, 0, 1, 5, 4 | Staff, role, executive, targeted profiles, formats |
| focused | 2, 0, 5, 4, 9 | Staff, role, targeted profiles, formats, mixed mail |
| balanced | 2, 1, 5, 4, 9 | Staff, executive, targeted profiles, formats, mixed mail |

Each batch is one search call with three query strings and up to ten results. Finance is the default function. Operations, IT and executive variants are available as `operations`, `it` and `executive`. The current position must identify the employer. Declared trading names may establish an alias. Similar names alone cannot. A profile without a headline now needs independent support plus a start date or employer support unless an employer channel is present. Eligibility runs before the three-person cutoff. The report retains the plan, parser version, stage counts and source references. Performance counts indicate coverage, not accuracy.

### Paired trial

Start from the two-field company file described above. Keep the output in a private directory. Use a clean checkout and installed web extra. This opt-in trial includes hypotheses even though ordinary CLI searches hide them.

```sh
d=local/paired-01
kw-research-plan local/companies.json "$d" --expanded
kw-search-trial "$d/inputs.json" "$d/live.json" --live --revision "$(git rev-parse HEAD)" --sweep
```

The trial rotates collection order across companies. It shares identical searches across methods, so all four plans together cost at most seven unique free search calls plus one domain-only MX lookup per company. Each method still sees five batches, in its original order. A failure invalidates the entire paired comparison for that company. The live command stops further searches and retains all remaining misses. A partial run exits unsuccessfully after writing the report. Never infer a winner from a partial trial.

The optional sweep projects every five-element subset of the fixed order 2, 0, 1, 5, 4, 8, 9. There are 21 subsets and no extra network calls. It does not try all permutations. Treat a winner selected after inspecting these results as exploratory. Reserve a new company cohort to evaluate it.

For offline comparisons use an existing finance corpus with the same numbered batches, opaque IDs and routing snapshot. The following command does not contact a provider.

```sh
kw-search-trial "$d/inputs.json" "$d/replay.json" \
  --discovery "$d/discovery" --mx "$d/mx.json" --revision "$(git rev-parse HEAD)" --sweep
```

The private ledger records the planned objectives and query strings, response digests, counts, elapsed milliseconds, failures and ordered batch IDs. The live tool discards raw result text. Repeating live searches can therefore give different results. Exact parser replay requires the separately collected, approved snapshots. Preserve the plan version alongside those snapshots and verify query provenance before interpreting a historical batch as equivalent. The SHA-256 receipt detects changes relative to a trusted copy. It does not authenticate the producer.

### Decision rule

1. Freeze predictions before accessing reference answers on the separate evaluator. Use the same evidence, parser, ranking, time window and per-company budget across methods.
2. Count the exact person and profile, person and email, and complete matching record at ranks one and three. Use one address per person before trying alternatives, with three total. Compare wins and losses by company. Preserve all misses. Report employer observations, third-party suggestions, patterns and mailbox status separately.
3. Independently collect employer pages for new companies. Withhold these snapshots from search. Review distinct person and role pairs without method labels, then rejoin the outcomes. Record ambiguous roles, other titles and missing evidence separately. A published role alone does not validate the associated profile or mailbox.
4. Keep the control until a challenger improves supported coverage on new companies without sacrificing first-choice quality, cost or review safeguards. Count repeated use of the same benchmark as development evidence. No method is promoted automatically.

### Staging diagnostics

Set `KW_CONTACT_SHADOW=1` on an isolated test worker to compare first-party extraction with the existing observations. This optional comparison uses up to eight already authorized HTML documents per job, with no additional fetches or inferred addresses. It skips partial permissions, targeted individuals, restricted departments, seniority filters and protected email pages. The receipt exposes only page and person counts under `collection_diagnostics.contact_shadow`. Overlap is by normalized name within the eligible roles and one job. Counts across jobs may include the same individual. The three-person shortlist and existing worker observation limits differ. The comparison never creates a claim or changes review status. Unset the flag to disable it.

A controlled check of Reacher backend v0.11.11 used the pinned Docker image digest `sha256:658de20fac2bc49360eb81c2ed365c5bdc9eb3285ff05f366328aeab990eba64`. The backend binary ran with a loopback DNS and mail simulator and no external network. The three synthetic cases produced safe, invalid and risky catch-all results. The corresponding parser tests use reserved test domains. No production mailbox result can be inferred from this check.
