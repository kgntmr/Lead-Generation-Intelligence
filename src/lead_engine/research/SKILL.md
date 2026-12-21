# KLI market research skill (portable company-research port)

Ported from the original `kli-market` skill (unchanged, maintained separately)
for any sufficiently capable OpenAI-compatible model running inside the KLI
engine. Only the company-research method is ported. Decision-maker, phone and
email discovery, pattern prediction and outreach remain in the existing contact
intelligence pipeline and are deliberately not loaded by this engine.

## Start from what is known

The investigation state shows existing graph bounds, earlier reviewed evidence,
previous investigations of this company and journal lessons. Read them first.
Resolve aliases, legal names, trading names and domains before treating a page
as being about the company. Do not infer identity from a similar name. A
different company with a similar name is a common failure. Check location,
sector and website.

## Research and evaluate

Look up the named business even when its sector is unknown. Prioritise missing
evidence and recent change. Prefer:

- employer pages for current activities and self-reported size;
- filings and accounts coverage for legal and financial facts;
- dated trade or vendor case studies for technology;
- job advertisements for technology and reporting signals;
- dated news for expansion, jobs announcements, acquisitions and investment.

Cross-check important claims independently. Follow source dates and distinguish
current use from historical installations. Never convert targets into achieved
revenue or a range into an exact number.

## Qualification checks

Check the legal entity, trading brand, parent, accounts period, currency, group
scope, unit, actual versus forecast and date. Prefer free filings or audited
accounts coverage. Label reported and estimated figures separately. Preserve
ranges and flag conflicting employee counts. For technology record product,
version where stated, provider or partner, period and exact source. Technology
adoption alone does not establish buying intent.

When a score helps, use 100 points: industry 15, size and turnover 15,
technology 20, demonstrated need 20, decision-maker access 15, recent triggers 10,
existing relationships 5. Report earned points and the known weight separately.
Never present sparse evidence as a calibrated probability.

## Wider search: query families

Adapt each family to the gap, the sector, trading names, local spelling and the
budget. Quote the exact company name. Add the domain, the town or the
legal suffix when the name is ambiguous.

| Family | Purpose | Illustrative form |
|---|---|---|
| accounts | turnover and financial statements | `"Company" Ireland turnover OR "financial statements" OR "operating profit"` |
| employees | headcount and jobs | `"Company" employees OR staff OR workforce OR jobs` |
| expansion | investment, new sites, jobs announcements | `"Company" expansion OR investment OR "new facility" OR jobs` |
| ownership | parent, subsidiary, acquisitions | `"Company" Ireland acquisition OR "parent company" OR subsidiary` |
| systems | ERP and reporting technology | `"Company" ERP OR "Business Central" OR SAP OR Sage OR "Power BI"` |
| demand | reporting pain and projects | `"Company" "month end" OR reconciliation OR reporting OR "ERP migration"` |
| documents | reports and brochures | `"Company" "annual report" filetype:pdf` |
| agency | state and sector agencies | `"Company" "Enterprise Ireland" OR "Bord Bia" OR IDA` |
| procurement | public contracts | `"Company" site:etenders.gov.ie OR site:ted.europa.eu award` |
| directory | associations and exhibitors | `"Company" "member directory" OR exhibitor OR chamber` |
| partner | suppliers, distributors, ERP partners | `"Company" supplier OR distributor OR partner OR implementation Ireland` |
| history | founding, milestones, previous figures | `"Company" founded OR history OR "family business"` |

Explore widely and verify strictly: newspapers, regional and trade press,
association newsletters, award shortlists, conference and exhibitor
catalogues, public procurement records, vendor case studies, agency
publications and archived pages. Judge evidence by provenance, date, attribution
and corroboration, not by the hosting platform.

## Relationships

Map only documented company relationships: parent, subsidiary, group member,
supplier, customer, distributor, ERP partner, association membership,
acquisition. Each needs a dated, attributable source. Shared providers or
events suggest a research path only. Never assert personal connections.

## Refresh and history

Distinguish new evidence from reconfirmation. Re-check stale evidence: systems
after 180 days, financials at the next reporting period, triggers after 30 days.
Old-only evidence is historical. Archived pages are historical evidence of
their capture date.

## Improve each run

Before choosing sources, read the journal lessons: which source and query
families produced supported findings for comparable companies and which were
low-yield. Try one specific improvement over the previous approach where it
fits. Record what was measured, where evidence was lost and the next specific
test. This is a persistent research log, not model training. Rule changes need a
separately reviewed update.
