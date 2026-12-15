# Comparing individual contact extraction

This offline development check compares components on the same first-party HTML. It measures extraction and historical agreement. It cannot establish current employment, mailbox delivery, independent accuracy or full discovery coverage.

## Reproduce the synthetic check

Use an isolated environment with network egress disabled. Install KLI's normal test and web dependencies plus aiohttp and aiolimiter in the evaluator. Place read-only checkouts alongside KLI and verify the revisions before use.

| Component | Checkout | Revision | License |
|---|---|---|---|
| OpenLeads | https://github.com/Samyrrrrrr990/openleads | ebb74cd23edbe3c8b72b46ce37319a3c78e289a7 | AGPL-3.0 |
| DataForge | https://github.com/Nuclear-Marmalade/dataforge | 4f73664d242c9f6fe1727b10e99eedaeadf24dcf | MIT |

Run from the KLI root in a fresh directory. Put KLI's src first to avoid the unrelated OpenLeads lead_engine.py module. The Python audit hook catches accidental network and subprocess calls. It is not a security sandbox.

```bash
set -eu
d=local/comparison-01
python scripts/contact_examples.py "$d"
export OPENLEADS_HOME="$PWD/local/openleads-home"
for engine in kli openleads dataforge; do
    checkout="../$engine"
    if [ "$engine" = kli ]; then checkout=.; fi
    PYTHONPATH="src:$checkout" python scripts/compare_contacts.py replay "$engine" \
      "$d/inputs.json" "$d/pages.json" "$d/out" --commit "$(git -C "$checkout" rev-parse HEAD)"
done
python scripts/compare_contacts.py score "$d/out" "$d/labels.json"
```

All engines see up to eight identical pages per account. The same KLI title taxonomy is applied to extracted roles. Each arm keeps the first three distinct records in page order. Missing pages remain in the denominator. The joint measure requires company domain, first and last names, title and at least one matching personal channel in one record. The field-specific counters use KLI's historical comparison rules. No company phone or shared inbox earns direct contact credit.

KLI uses its JSON-LD and visible document parsers. OpenLeads uses extract_people, extract_emails and the intersection with candidate_emails. DataForge uses parse_page, extract_people, plain email, mailto and JSON-LD extraction plus match_person. Both external adapters require an unambiguous observed match. They do not map corporate profiles or company phone numbers onto individuals. An address match elsewhere on a page can still be erroneous. These are isolated parser checks, without search, LLMs, SMTP, decoding protected addresses or outbound messages.

The development set has seven positive layouts, four negative controls and one missing page. KLI was improved against these examples, so they are unsuitable as an independent test set.

## Private historical run

Use the original unmodified CSV in a separate evaluator. The prepare command checks its pinned SHA-256. Verify the count is 47. Keep labels and the original CSV off the runner.

```bash
python -m lead_engine.contact_benchmark prepare original.csv inputs.json labels.json --original
```

Transfer only inputs.json to the isolated runner. Build pages.json from approved first-party snapshots as an object keyed by opaque input ID, each value an ordered array of objects with only url and html. Use the same reviewed public pages and budgets for every engine. Exclude protected and unapproved content, historical answer lists, exported contacts and enriched graphs. Supply empty lists where no snapshot exists. Run the replay loop above with the private inputs and page paths, then transfer all three frozen outputs and receipts to the evaluator before scoring. All artifacts stay private. Check the original denominator, report missing pages, include separate live KLI API results from contact_benchmark and independently review false associations before considering runtime integration.

## Decision-maker exports

On the authenticated /v1/lead-requests/{ident} routes, append ?decision_makers_only=true to GET /contacts, POST /export or GET /spreadsheet. This filters existing reviewed projections to currently qualified companies and named current roles with a LinkedIn profile, reviewed work phone or eligible observed email. Published emails can still have unknown delivery status. Default exports retain company fallback rows. This change does not add either external repository to the deployed service.
