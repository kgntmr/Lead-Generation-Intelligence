# Professional person-to-person relationship discovery

Use in non-blind market research, enrichment and connection mapping. Run `python3 scripts/market.py people-links INPUT.zip` for aggregate coverage and add an exact full name or stable person ID to inspect corresponding sourced edges in either direction. Resolve identity using employer, dates and context before any write; do not rely on a name alone.

## Research and evidence
- **Documented:** explicit business relationship or formal corporate role, not necessarily friendship. Look for co-founders, jointly running a business, shared directorship documented by registry/company, explicitly described collaboration, explicit reporting line, succession, named representatives on opposing sides of a documented acquisition. Record precise direction, scope and period.
- **Shared context, not direct personal ties:** both explicitly co-listed in a named leadership team or explicitly named as participants in a particular project. Do not equate undated staff lists, event attendance, same company, past employer, photo adjacency, surname, provider, social-media connection or title seniority with acquaintance, collaboration or reporting lines. Use existing company affiliations or research gaps instead. Avoid manufacturing a complete clique of staff/board members: research bounded relevant pairs.
- **Historical and conflicting:** use historical for dated past projects/roles/founding events, conflicting for disputed evidence. Undated team pages do not establish current tenure. Record business roles only; no private-life or family relationship dossiers, referrals, introduction assumptions, contact scraping, private-profile access or outreach.

Start with relevant existing decision-makers; review prior role/company links and lessons. Search original leadership bios, dated appointments/succession, corporate director registers, transaction announcements, partner project cases, professional association committees and named joint business activity. `people_links.queries(person,company,other=None)` proposes public searches. Verify full original source pages and exact named blocks; reconcile legal employer and dates. If blocked use an accessible alternative or leave a gap; don't assert a link from snippets alone. If a new counterparty is supported, resolve it and classify foreign/partner context separately from customer prospects. Keep P0 named mobile/email priority.

## Persistence contract

Append one fact per reviewed relationship source. Supported fields/evidence kinds:

| Predicate | Evidence kind | Direction |
|---|---|---|
| co_founded_with | founding_statement | symmetric |
| co_leads_with | joint_leadership_statement | symmetric |
| co_director_with | director_register or joint_directorship_listing | symmetric |
| worked_with | explicit_business_collaboration | symmetric |
| reports_to | explicit_reporting_line | subject reports to object |
| succeeded | explicit_succession or director_change_record | subject succeeded object |
| transaction_counterpart_with | named_transaction_roles | symmetric, two business contexts |
| co_listed_leadership_with | named_leadership_listing | symmetric, shared context |
| shared_project_context_with | named_project_participation | symmetric, shared context |

Use observed/corroborated/historical/conflicting basis only. Resolve both people and one or two company IDs. Use a stable context key per relationship context (e.g. leadership-team, board, founding, acquisition-2024-01-31); not retrieval date. Example with synthetic entities:

    {"subject":"@p","object":"@q","field":"co_leads_with","reported":{"context_company_ids":["@c"],"context_key":"leadership","evidence_kind":"joint_leadership_statement","summary":"Employer describes both executives as jointly running operations.","source_reviewed":true},"url":"https://example.org/about","checked":"2026-01-02","as_of":"undated employer statement","basis":"observed","note":"Joint business leadership only; reporting line and introductions unknown.","days":90}

The write guard canonicalizes symmetric pairs, requires reviewed evidence classification and company scope, disallows predicted/self/suppressed links and skips unchanged evidence from the same source, scope, basis and period. It does not adjudicate source truth. Legacy co-founder claims remain preserved; normalize only after re-reviewing a source. Do not count as new pairs. Use independent corroboration where possible, not mirrored releases. Recheck historical/conflicting links before use. Retrieval separates documented, shared-context, historical and legacy evidence; sets may overlap. No multi-hop path proves direct acquaintance, referral access or willingness, nor does a company edge automatically establish person connections.

Compare people-links before/after each run. Report new pairs vs new evidence on existing pairs, context vs documented ties, historical, conflicts and gaps. Aim for 3–5 useful pair checks during a normal daily market run; deeper targeted passes may research more. Log actual sources/methods, coverage, failures and next steps in the private graph journal. Persist to same version-checked graph; optionally export private relationship CSV with both people and IDs, predicate, company context, source, period, checked, basis and caveat. Never put actual graph data into portable skill.
