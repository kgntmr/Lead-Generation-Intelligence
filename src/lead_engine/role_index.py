"""Role-only page index. A remembered URL is a priority hint, never a seed."""
from collections import Counter
import re

from bs4 import BeautifulSoup
from sqlalchemy import func, literal_column, select
from .titles import CONCEPTS
from .production_store import jobs, source_policies, utcnow
from .document_evidence import documents

_TERMS = {
    key.replace('.', ''): [v for v in [spec['label'], *spec['aliases']] if len(v)>2]
    for key, spec in CONCEPTS.items()
}
_TERMS['team'] = ['leadership team', 'management team']
_PATTERNS = {
    term: re.compile(r'\b(?:'+'|'.join(map(re.escape, phrases))+r')\b', re.I)
    for term, phrases in _TERMS.items()
}


def encode(raw):
    soup = BeautifulSoup(raw, 'html.parser')
    for el in soup.select('style,script,noscript,template,iframe,[hidden],[aria-hidden=true]'):
        el.decompose()
    heading = '\n'.join(t.get_text(' ',strip=True) for t in soup.select('title,h1,h2,h3'))
    body = soup.get_text('\n',strip=True)
    words = []
    for token, pattern in _PATTERNS.items():
        count = len(pattern.findall(body)) + 2*len(pattern.findall(heading))
        words.extend([token] * min(6,count))
    return ' '.join(words)


def terms_for(ids):
    return sorted({key.replace('.', '') for key in ids if key in CONCEPTS} | {'team'})


def priority(encoded, terms):
    counts = Counter(encoded.split())
    return sum(counts[t] for t in terms)


def remembered(c, job, company_id, mode, ids):
    from .contact_queue import tasks, requests

    from .store import sources,suppressions
    policy = (select(source_policies.c.id).join(sources,sources.c.id==source_policies.c.source_id)
              .where(source_policies.c.id==job['policy_id'],source_policies.c.enabled,
                     source_policies.c.expires_at>utcnow(),sources.c.approved_local!=0,
                     ~select(suppressions.c.entity_id).where(suppressions.c.entity_id==company_id).exists()))
    if not c.execute(policy).first():
        return []
    actor = (select(requests.c.actor).join(tasks, tasks.c.request_id == requests.c.id)
             .where(tasks.c.job_id == job['id']).scalar_subquery())
    d = documents.c
    terms = terms_for(ids)
    # Restrict both the history and its superseding records to the same owner.
    history = (select(d.id,
                      func.row_number().over(partition_by=d.document_url,
                          order_by=(d.retrieved_at.desc(), d.id.desc())).label('seq'))
               .join(jobs, jobs.c.id == d.job_id)
               .join(requests, requests.c.id == d.request_id)
               .where(d.company_id == company_id, d.mode == mode,
                      d.source_category == 'first_party', d.expires_at > utcnow(),
                      requests.c.actor == actor, jobs.c.policy_id == job['policy_id'])
               .subquery())
    query = (select(d.document_url,d.role_terms).join(history,history.c.id==d.id)
             .where(history.c.seq==1,d.role_terms.is_not(None)))
    if c.dialect.name == 'postgresql':
        config = literal_column("'simple'::regconfig")
        query = query.where(func.to_tsvector(config, d.role_terms).bool_op('@@')(
            func.to_tsquery(config,' | '.join(terms))))
    rows = [(priority(encoded,terms), url) for url, encoded in c.execute(query)]
    return [url for score,url in sorted(rows,key=lambda x:(-x[0],x[1])) if score][:100]
