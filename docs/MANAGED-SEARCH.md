# Managed company search

Install with `python -m pip install -e '.[research]'`. Keep the SQLite index, snapshots and reports in a private directory outside the repository. Reports can contain personal data. Each run needs a fresh output filename.

## Run a search

Use one or more `--provider` flags to opt in. Each selected external service can see the company query. The original `--search` runs the separate Parallel control. For local extraction alone, use only `--pages`.

```sh
umask 077
mkdir -p "$HOME/kli-private"
cd "$HOME/kli-private"
kw-find-contacts "Example Foods Ltd" example.org managed.json \
  --provider parallel --provider mwmbl --provider you \
  --budget 6 --method targeted --index usage.sqlite
```

Add `--pages pages.json` for approved employer snapshots. Each HTML entry in the JSON list has a `url` and `html`. Search results can yield pending profile references. Only contact details independently supported by supplied employer pages can appear as direct channels. `--research` includes unverified hypotheses separately. Optional `--mx` checks domain routing via public DNS. It cannot verify delivery to a person.

The manager checks the cache, then scores employer pages. It visits enabled providers in the order below within each batch, regardless of flag order. It stops on a requested-function contact with a profile and published channel, the end of the plan or the lookup budget (default 8, range 1–13). A locator runs once and proposes links for review. It cannot establish current employment or add an address. The four web providers can contribute contact evidence. Their upstream indexes can overlap.

| Flag value | Source and role | Daily ceiling | Monthly ceiling | Minimum seconds |
|---|---|---:|---:|---:|
| yacy | Private index of approved page links | 500 | 10,000 | 0 |
| searxng | Self-hosted web metasearch | 60 | 1,000 | 3 |
| mwmbl | Public web API | 40 | 1,000 | 1.1 |
| you | You.com free MCP web search | 100 | 3,000 | 1 |
| parallel | Keyless MCP web search | 50 | 1,000 | 1 |
| gdelt | News links | 30 | 600 | 6 |
| commoncrawl | Indexed employer URLs | 20 | 400 | 6 |
| wayback | Internet Archive employer URLs | 20 | 400 | 6 |

These local UTC caps count attempted managed lookups, including failures. Upstreams may impose stricter limits. A Parallel lookup may contain several query strings. MCP setup, collection metadata, DNS and SearXNG upstream requests are separate network traffic. There is no paid fallback. Check source terms before enabling an adapter, including Mwmbl's registration guidance and SearXNG upstream restrictions.

Share one `--index` across runs (default `~/.local/state/kli/search.sqlite`). Other files and the original control have separate accounting. Complete reports expire after 24 hours. Raw snippets are excluded from the cache. Duplicate searches, quota limits and cooldowns are recorded in `methodology.runs`. On failure the provider is skipped for the rest of the run. The manager saves the partial report and exits nonzero. A 429 pauses the source for at least an hour.

## Optional local services

From the repository root, initialize two separate secrets once and persist them privately. YaCy uses its password when the volume is first initialized. Restore the same password for subsequent imports.

```sh
export KLI_SEARCH_SECRET="$(openssl rand -hex 32)"
export KLI_YACY_SECRET="$(openssl rand -hex 32)"
docker compose -f deploy/search.compose.yml up -d
kw-yacy-index "Example Foods Ltd" example.org "$HOME/kli-private/pages.json" --approved
```

SearXNG listens on loopback port 18088 and sends queries to its configured engines. YaCy listens on loopback port 18090 through a relay. Its index is on an internal network. Import publishes only the company label, approved URLs and recognized role labels. Review URLs before importing. Stop services with `docker compose -f deploy/search.compose.yml down`. The named index volume persists.

## Compare methods

```sh
cd "$HOME/kli-private"
kw-find-contacts "Example Foods Ltd" example.org comparison.json \
  --provider parallel --provider mwmbl --provider searxng \
  --compare-sources --method targeted --budget 6 --index usage.sqlite
```

Comparison gives each web provider the same single query per round, starting with role and then profile searches where available. It scores each provider and their union from the same responses. Compare only trials with `paired_complete` true. Inspect batches, query text, timing, hashes and contact counts in the report. Contact counts alone cannot measure accuracy.

For an offline comparison, supply the same company inputs, employer snapshots, frozen Parallel batches and MX observations to both methods. Run from the repository root.

```sh
rev="$(git rev-parse HEAD)"
cd "$HOME/kli-private"
kw-contact-recovery inputs.json pages.json discovery mx.json control.json --revision "$rev" --control-method baseline
kw-contact-recovery inputs.json pages.json discovery mx.json manager.json --revision "$rev" --managed-method baseline
```

These two modes select the same five planned batches. Omitting both flags preserves the extended historical replay. A Parallel-only replay tests regressions and cannot estimate the benefit of other engines. Freeze predictions before referencing answers in an independent evaluator. Never place benchmark labels in KLI, the search index or the replay inputs.
