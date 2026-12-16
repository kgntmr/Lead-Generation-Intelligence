# Personal research pilot

Install the research extra and apply Alembic revision 0012_role_index before starting updated services. Keep inputs, exports, credentials and evidence files in a private location outside version control. The default five-search plan remains the comparison method.

~~~sh
python -m pip install -e '.[research,postgres]'
alembic upgrade head
kw-find-contacts 'Example Foods Ltd' example.org control.json --pages pages.json
kw-find-contacts 'Example Foods Ltd' example.org trial.json --pages pages.json --enhanced
kw-evidence-search 'Example Foods Ltd' example.org sources.json --pages pages.json --cro 123456
~~~

Supply an array of up to eight authorized employer snapshots with URL and HTML fields, for example [{"url":"https://example.org/team","html":"<h1>Our team</h1>"}]. The commands above run offline. Use fresh output filenames.

## Discovery

* Add one --source option per requested service to kw-evidence-search. Choices are commoncrawl, gleif, ted and gdelt. They receive the company name or domain only. Common Crawl uses two calls to identify the current collection and search its URL index. The others use one each. The report records parameters, status, response hashes when available, and pending locators. A failed lookup exits nonzero after saving partial results. The tools never follow returned links.
* Supply --registration AUTHORITY NUMBER for exact GLEIF registration matching. Other names retain their reported types. Previous names and a cleanco suffix suggestion are review material only. The optional --directory argument accepts a saved HTML premises table with trading name and approval number. The approval number identifies a premises record. Check county and employer separately.
* Review relevant links before registering sources with the existing scoped collector. The offline report compares role coverage of employer news pages using Trafilatura and the regular parser. Domain grouping uses tldextract with its bundled suffix list and no network refresh. Discovery requires manual ownership, scope and effective-date review before a domain can be used.
* Set KW_ROLE_INDEX=1 on the contact worker for repeat scoped first-party collections. Expiring receipts hold bounded taxonomy tokens. PostgreSQL uses a GIN search and SQLite uses the same ranking weights locally. Only the latest page per owner, policy, company and mode can affect ordering. Only newly encountered links are considered. Robots, path restrictions, suppression and budget checks remain in force. Existing receipts gain tokens when re-collected.
* Set KW_LINKED_BIOS=1 on the contact worker for pending observations from single-profile leadership biographies. No profile site is fetched. Unset both variables to revert to ordinary traversal and parsing.

## Compare contact methods

The enhanced finder combines first-party structured and visible records with the directory parser. RapidFuzz suggests possible name variants at one employer for manual review. Dated departures can withhold contacts. Distinguish a link published on an employer page from an independent profile result. Only the latter supplies an additional publisher.

Add --company-id with the local legal entity ID for a reviewed website. A current reviewed alias can replace one query within the five-batch plan when --search is enabled. That switch calls the existing keyless search service. The optional --research flag keeps predictions in a separate field. The index distinguishes trial and control results.

For offline comparisons run kw-contact-recovery with and without --enhanced in different output directories against identical company-only snapshots, discovery batches and routing data. Freeze each prediction set before external scoring. Never supply a reference contact export to the research commands. Compare exact agreement separately from coverage, attempted lookups and mailbox assessments.

## Reacher on a private host

The Compose file pins the Reacher 0.11.11 backend. It publishes only a loopback port and requires authentication. Configure a random hexadecimal KW_REACHER_SECRET of at least 24 characters, KW_REACHER_HELLO_NAME matching your verifier host and KW_REACHER_FROM_EMAIL for your own business sender. Run the CLI on that same host with KW_DATABASE_URL for the verifier role. Keep secrets out of shell history.

~~~sh
docker compose -f deploy/reacher.compose.yml up -d
kw-reacher --claim-id REVIEWED_CLAIM_ID --live
docker compose -f deploy/reacher.compose.yml down
~~~

Each explicit live invocation permits DNS and an SMTP check of a current, accepted, published work address. Remote mail servers can observe these checks. No outreach message is sent. Outbound SMTP access, DNS and appropriate network isolation are needed. Restrict the verifier's outbound network from internal services and metadata endpoints. Check applicable provider terms before live use.

The verifier rejects predicted addresses and requires reviewed employment and domain scope. It reserves zero cents per attempt with a limit of 25 daily checks. The ledger records an ambiguous dispatch as review_required and blocks retries. A completed inconclusive result expires after one day. Other results expire after 30 days. The result is local evidence only. A catch-all or transient response cannot establish mailbox ownership or deliverability. Existing independent verification and export rules remain unchanged.
