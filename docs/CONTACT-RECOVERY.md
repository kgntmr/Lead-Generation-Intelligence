# Decision-maker research

Install the checkout with the web extra for network access. The commands below run from the project root. All outputs are private, create-only research files. Keep them outside version control. The commands do not update a lead request, mark contacts reviewed, probe inboxes or send messages.

## One company

```sh
python -m pip install -e '.[web]'
kw-find-contacts "Example Foods Ltd" example.org local/run-01.json --search --mx
```

Replace the example with the known employer and its official domain. The search flag sends up to five company-only queries to the anonymous Parallel MCP endpoint. An error stops further requests. A partial result is saved and the command exits unsuccessfully. There is no paid fallback. The optional MX flag sends the domain to Google DNS. Mail routing does not establish mailbox existence.

The private report has up to three pending contacts, ranked with finance roles first. Name-only search headings are held back when a profile is the sole channel. Each contact must have an individual profile reference, published work address or labelled direct office number. A search result can be stale or refer to a namesake. Confirm the current employer, title, region and channel before downstream use. The report excludes inferred email addresses and raw search snippets. Check the search completion counts even when there are no contacts.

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

The plan produces company inputs, domains, and a query plan keyed by opaque ID. For approved, replayable evidence, put snapshots in `pages.json` keyed by ID, with each value an array in the above format. Use an empty object for no pages or for an offline MX file. The optional discovery inputs are separately collected public evidence, up to seven files per company named `discovery/<id>-0.json` through `discovery/<id>-6.json`. Each holds up to ten objects with string fields `url`, `title`, `excerpt` and optional `date`. The last batch is optional supplementary evidence. The live command does not archive search responses. Use the same fixed evidence across parser versions.

```sh
kw-contact-recovery "$d/inputs.json" "$d/pages.json" "$d/discovery" \
    "$d/mx.json" "$d/predictions.json" --revision "$(git rev-parse HEAD)"
```

The replay records input hashes and a separate prediction receipt. Use a fresh output path for each run. Keep companies with zero results in the denominator. The replay separates observed email addresses from research hypotheses. For email scoring, take one address per ranked person before considering a second, up to three addresses total per company. Score name, role and profile together for the same person. Track work email separately by origin. Historical agreement does not confirm delivery.

For the previously reviewed contact API and spreadsheet filters see [Offline contact comparison](OFFLINE-CONTACT-COMPARISON.md).
