# Private research graph

Install with `python -m pip install -e '.[research]'`. Keep the graph, cache, company manifests, employer snapshots and outputs outside the repository. The graph reuses KLI's entities, claims, source snapshots, review decisions and NetworkX projection in a dedicated local SQLite file. The graph is opt-in. It persists across processes and outlives the 24-hour search cache.

## Collect and reuse evidence

From a private directory, use the same graph path for successive runs. The following example assumes a saved JSON list of up to eight approved same-domain pages in `pages/example.org.json`. Each page needs a URL and either HTML or an excerpt. Role cards and dated mentions require HTML.

```sh
umask 077
export KLI_KNOWLEDGE_PATH="$PWD/research.sqlite"
kw-find-contacts "Example Foods Ltd" example.org first.json --pages pages/example.org.json
kw-find-contacts "Example Foods Ltd" example.org second.json \
  --provider parallel --method targeted --budget 3 --index usage.sqlite
kw-knowledge "Example Foods Ltd" example.org review.json --knowledge "$KLI_KNOWLEDGE_PATH"
```

The second command is a live search. If the first pass found an undated CFO card, the next targeted finance search prioritizes a public profile query with the company name and the taxonomy label Chief Financial Officer. The query contains no person name or contact details. See `methodology.knowledge_role` and `methodology.plan`. The hint changes query order and the first query in that batch within the original budget. Baseline plans without a profile batch prioritize the role batch instead.

Hints apply only to the same normalized company name and exact domain. They expire 30 days after first ingestion of that page snapshot. Repeating an identical snapshot preserves the original timestamp. Suppressed or rejected claims, known departures, dated cards, press quotes and appointments are excluded from hints. A role hint cannot establish current employment. Ordinary managed searches use the graph when configured. Paired trials preserve their fixed queries. The original control remains available with `--search`. Use `--no-knowledge` for a finder run with no graph access. Offline benchmark replay has no graph access.

## Repeat a batch

Create `companies.json` with company-only inputs such as the following.

```json
[{"company_name":"Example Foods Ltd","company_domain":"example.org"}]
```

```sh
kw-collect companies.json pass-001 --knowledge research.sqlite --pages-dir pages
kw-collect companies.json pass-002 --knowledge research.sqlite \
  --provider parallel --method targeted --budget 3 --index usage.sqlite
```

Each invocation performs one finite pass over 1–100 distinct domains. Use a fresh output directory per pass. The first example runs offline. When supplying a pages directory, provide a file named DOMAIN.json for every company, using an empty list for a company with no pages. The second example sends company queries to a selected provider. Additional providers follow the [managed search limits](MANAGED-SEARCH.md). The budget is per company and the shared index enforces provider limits. Partial searches save available observations and exit nonzero after writing the summary. No recurring job is installed.

## Inspect and review

Use `kw-knowledge` with repeatable `--report` arguments to import trusted prior finder JSON for the same company, or `--pages` for local snapshots. A prior report can only recover evidence that it actually saved. Never pass benchmark labels or third-party exports. Use the private graph with standard KLI commands in the same directory.

```sh
kw-leads --db sqlite:///research.sqlite graph private.graphml
kw-leads --db sqlite:///research.sqlite review CLAIM_ID rejected
kw-leads --db sqlite:///research.sqlite suppress ENTITY_ID "Private research opt-out"
```

- A company and person connect through sourced role observations. Each claim retains a source URL, digest, status and ingestion time. Dated mentions carry publication dates when recognized. Search digests fingerprint normalized observations. The database excludes raw page bodies and snippets.
- Repeating the same observation is idempotent. Shared canonical profile and normalized name at the same employer identify a person. Without a profile, records remain scoped by page, name and role. Similar names, conflicting profile names, multiple roles and possible cross-page duplicates appear in the review list. Contact channels stay with their original source identity.
- Profile references that failed selection are unconfirmed leads. Archived pages stay pending. Direct channels and search candidates require review. With `--research`, email predictions have inferred status and cannot be accepted as evidence. No automatic publication, outreach or mailbox probing occurs.
- Review and suppression operate on the selected database. This local research file is independent of the production graph. A suppression here hides graph evidence from future planning. It cannot revoke previously saved reports, other databases or search cache entries. Keep private files under your own retention controls.
