# Evidence validation

How your proposals are checked (deterministically, after you propose):

1. The source must have been retrieved in this investigation and the passage
   must exist in it.
2. Your quote must appear in that passage (whitespace and quote-mark
   differences are tolerated; paraphrase is rejected). Quote the shortest
   complete sentence that states the fact, at most 400 characters.
3. The company must be identified: a first-party source, or the passage or
   document title names the company or a recorded trading name.
4. Every number you report must appear in the quote with the right unit.
   Revenue needs a currency and a multiplier, for example "€12.4m",
   "£3 million" or "EUR 7,500,000".
5. Qualifiers are read from the quote itself: "more than / over / in excess of"
   gives a lower bound, "up to / under / fewer than" an upper bound, "about /
   approximately / around / circa / nearly" an approximate value, and "between X
   and Y" or "X–Y" a range. If your bounds disagree with the quote, the quote
   wins and the correction is recorded.
6. Period comes from a year in the quote, otherwise the document date,
   otherwise unknown. Forecasts, targets and plans are never accepted as achieved
   figures.
7. Scope words (group, worldwide, site, plant, factory, division) mark the
   claim's scope.
8. Duplicates are merged and conflicting figures are kept and flagged.

Accepted claims are **source-supported and pending review**. Rejections come
back with a reason. Fix the reason (a better quote, the correct passage) or move
on. Do not re-propose a rejected claim unchanged.

Claim fields you can propose:

| field | meaning | required arguments |
|---|---|---|
| employees | headcount, staff, jobs | value or lower/upper, basis (employees, jobs, staff) |
| revenue | turnover or sales | value or lower/upper, currency, period if stated |
| erp_system | ERP product in use, planned or replaced | product, status (live, implementing, selected, replaced, mentioned) |
| reporting_technology | BI, reporting, analytics, Excel, data tools | product, status |
| business_activity | what the company does, sites, markets | text (short, from the quote) |
| historical_change | expansion, acquisition, investment, jobs announcement | text, period if stated |
| company_relationship | parent, subsidiary, supplier, distributor, partner | relationship, counterparty |
