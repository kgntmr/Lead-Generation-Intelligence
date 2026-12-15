# Decision-maker research

Install the checkout with the web extra for network access. The commands below run from the project root. All outputs are private, create-only research files. Keep them outside version control. The commands do not update a lead request, mark contacts reviewed, probe inboxes or send messages.

## One company

```sh
python -m pip install -e '.[web]'
kw-find-contacts "Example Foods Ltd" example.org local/run-01.json --search --mx
```

Replace the example with the known employer and its official domain. The search flag sends up to five company-only queries to the anonymous Parallel MCP endpoint. An error stops further requests. A partial result is saved and the command exits unsuccessfully. There is no paid fallback. The optional MX flag sends the domain to Google DNS. Mail routing does not establish mailbox existence.

The private report has up to three pending contacts, ranked with finance roles first. Name-only search headings are held back when a profile is the sole channel. Each contact must have an individual profile reference, published work address or labelled direct office number. A search result can be stale or refer to a namesake. Confirm the current employer, title, region and channel before downstream use. The default report excludes inferred email addresses and raw search snippets. Check the search completion counts even when there are no contacts.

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

Run a bounded search with the installed web extra. Keep the index private to one operator and one research purpose. The five live queries cover employer staff pages, finance and other leadership roles, trade directories, news, PDF results and corporate email conventions. PDF search uses text returned by the search service. The approved document worker handles full PDF extraction.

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
