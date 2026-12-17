"""Plan company/title queries only. Adapt order inside the existing five-job budget."""
import re

from .titles import CONCEPTS, normalized


def title_plan(plan, company, domain, options, reviewed):
    # Never use discovered names, snippets, graph text or predicted channels as queries.
    if not re.fullmatch(r"[\w &.,'’()-]{2,160}", company):
        raise ValueError('Expected company name')
    titles = options.titles
    if any(not re.fullmatch(r"[\w &,+/'’()-]{2,120}", t) or not any(c.isalpha() for c in t)
           for t in titles):
        raise ValueError('Expected plain job titles')
    primary = titles[0]
    alternatives = list(titles)
    key = options.matcher.classify(primary).get('concept')
    if key and options.mode != 'exact':
        spec = CONCEPTS[key]
        for label in [spec['label'], *spec['aliases']]:
            if (len(label) > 2 and normalized(label) not in {normalized(t) for t in alternatives}
                    and options.matcher.classify(label)['match'] == 'equivalent'):
                alternatives.append(label)
    alias = reviewed[0] if reviewed else company
    batches = {job['batch'] for job in plan}
    for job in plan:
        batch = job['batch']
        if batch in (0, 5):
            prefix = 'site:linkedin.com ' if batch == 5 else ''
            queries = [f'{prefix}{company} {t}' for t in alternatives[:3]]
            if reviewed and batch == (5 if 5 in batches else 0):
                queries = queries[:2]+[f'site:linkedin.com {alias} {primary}']
        elif batch == 1:
            queries = [f'{alias} {t} team' for t in (alternatives[1:3] or [primary])]
            queries.append(f'{company} {primary} directory')
        elif batch == 2:
            queries = [f'site:{domain} {primary} contact', f'site:{domain} meet team email',
                       f'site:{domain} {primary} filetype:pdf']
        elif batch == 8:
            queries = [f'{company} {primary} appointment', f'{company} {primary} trade directory',
                       f'{company} {primary} filetype:pdf']
        else:
            continue  # Preserve domain email-pattern queries.
        job.update(search_queries=queries, objective=(
            f'Find current {", ".join(titles[:3])} at {company} ({domain}). '
            'Use public employer pages, professional profiles and trade directories.'))
    return sorted(plan, key=lambda j: j['batch'] != (0 if 0 in batches else 5))


def choose(remaining, report, *, prior_card=False):
    """Choose one unused job and log which evidence was missing."""
    strong = [r for r in report['rows'] if r['title_match'] in ('exact', 'equivalent')]
    review = [r for r in (report.get('sections') or {}).get('review', ())
              if r.get('title_match') in ('exact', 'equivalent')]
    def explained(row, *marks):
        text = row.get('identity_explanation') or ''
        text = text if isinstance(text, str) else ' '.join(text)
        return any(m in text for m in marks)
    employer_gap = ('reviewed_parent_company', 'reviewed_subsidiary_company', 'abbreviated_employer',
                    'truncated_employer', 'related_company_claim')
    if not strong and any(explained(r, *employer_gap) for r in review):
        # Requested title found, employer unconfirmed: reviewed aliases first (batch 1).
        order, reason = (1,5,0,2,8), 'missing_employer_confirmation'
    elif not strong:
        if prior_card:
            order, reason = (5,0,1,2,8), 'prior_employer_card'
        else:
            order, reason = (0,5,1,2,8), 'missing_requested_title'
    elif not any(r['contact_linkedin_profile_url'] for r in strong):
        order, reason = (5,0,1,8,2), 'missing_profile'
    elif (not any(r['identity_confidence']=='high' for r in strong)
          and any(explained(r, 'latest_dated_role', 'title_disagreement') for r in strong)):
        # Role change or stale title: recent appointment announcements (batch 8).
        order, reason = (8,2,0,1,5), 'missing_current_employment'
    elif not any(r['identity_confidence']=='high' and r['contact_linkedin_profile_url'] for r in strong):
        order, reason = (2,8,0,1,5), 'missing_corroboration'
    else:
        order, reason = (2,4,9,8), 'missing_direct_channel'
    job = min(remaining, key=lambda j: order.index(j['batch']) if j['batch'] in order else len(order))
    remaining.remove(job)
    return job, reason
