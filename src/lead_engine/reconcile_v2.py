"""Conservative identity reconciliation for the opt-in contact finder."""
from collections import defaultdict
import re

from .research_evidence import person_key, family
from .titles import normalized


def compatible(a, b):
    """For a shared profile only. Never match different full middle names."""
    x,y = person_key(a), person_key(b)
    if not all((*x,*y)):
        return normalized(a)==normalized(b)
    if ''.join(x)==''.join(y):
        return True  # Hyphenated or spaced compound names.
    if x[0]!=y[0] and not (min(len(x[0]),len(y[0]))==1 and x[0][0]==y[0][0]):
        return False
    if ''.join(x[1:])==''.join(y[1:]):
        return True
    if x[-1]!=y[-1]:
        return False
    if len(x)==2 or len(y)==2:
        return True
    return len(x)==len(y) and all(i==j or min(len(i),len(j))==1 and i[0]==j[0]
                                    for i,j in zip(x[1:-1],y[1:-1]))


def resolve_records(profiles, staff, review):
    """Reconcile only one-to-one profile/name/role matches, before channel binding."""
    # An employer record naming a spelling variant joins exactly one profile of
    # the same role; with two candidates it stays separate.
    for entry in staff:
        if entry.get('url'):
            continue
        hits=[p for p in profiles if not p.get('ambiguous') and p['concept']==entry['concept']
              and person_key(p['name'])!=person_key(entry['name']) and compatible(p['name'],entry['name'])
              and person_key(p['name'])[-1]==person_key(entry['name'])[-1]]
        if len(hits)==1 and not any(person_key(p['name'])==person_key(entry['name']) for p in profiles):
            entry['name']=hits[0]['name']
    owners=defaultdict(list)
    for p in profiles+staff:
        if p['url']:
            p['url']=p['url'].casefold()
            owners[p['url']].append(p)
    for url, hits in owners.items():
        names=sorted({p['name'] for p in hits},key=lambda n:(-len(n.split()),-len(n),n))
        if (len({p['concept'] for p in hits})!=1 or
                not all(compatible(a,b) for i,a in enumerate(names) for b in names[:i])):
            review.append(dict(url=url,review='profile_conflict'))
            for p in hits:
                p['ambiguous']=True
                p['identity']=dict(confidence='low',explanation=['profile_conflict'])
            continue
        for p in hits:
            p['name']=names[0]
    # A phone conflict must never resolve by last write.
    phones=defaultdict(set)
    owners_by_phone=defaultdict(set)
    for p in staff:
        if p.get('site_phone'):
            phones[person_key(p['name'])].add(p['site_phone'])
            owners_by_phone[p['site_phone'].split(' ext ')[0]].add(person_key(p['name']))
    for p in staff:
        if len(phones[person_key(p['name'])])>1 or len(owners_by_phone[(p.get('site_phone') or '').split(' ext ')[0]])>1:
            p.pop('site_phone',None)
            p.pop('phone_source',None)
    return [p for p in staff if not p.get('ambiguous')]


def apply_graph(people, observations, review, domain):
    """Use employer evidence only. No channel transfer, inferred or self-reinforcing votes."""
    from .profile_recovery import source_host
    if any(row.get('domain') != domain for row in observations):
        raise ValueError('Research graph scope mismatch')
    survivors=[]
    for person in people:
        origins={family(source_host(u)) for u in person['identity_sources']}
        votes=set()
        conflicts=set()
        departed=False
        for row in observations:
            if row['predicate'] not in {'departure_report', 'employer_mention'}:
                continue
            v=row['value']
            same_profile=(v.get('profile') and person['url'] and
                          v['profile'].casefold()==person['url'].casefold())
            name_key=person_key(person['name'])
            same_name=(person_key(v['name'])==name_key if all(name_key)
                       else normalized(v['name'])==normalized(person['name']))
            if not same_name and not (same_profile and compatible(v['name'],person['name'])):
                if same_profile:
                    conflicts.add('profile_name_conflict')
                continue
            if row['predicate']=='departure_report':
                if not person['start'] or person['start']<=v['departure']:
                    departed=True
                continue
            if (v.get('kind') != 'card' or v.get('published')
                    or source_host(row['source']) != domain):
                continue
            if v.get('profile') and person['url'] and not same_profile:
                conflicts.add('different_profiles')
            elif v['concept']!=person['concept']:
                conflicts.add('different_roles')
            else:
                votes.add(row['source'])
        if departed:
            review.append(dict(name=person['name'],review='graph_departure'))
            continue
        if conflicts:
            person['ambiguous']=True
            person['identity']=dict(confidence='low',explanation=sorted(conflicts))
            review.append(dict(name=person['name'],review='graph_conflict',reasons=sorted(conflicts)))
        elif not person.get('ambiguous'):
            for url in sorted(votes):
                publisher=family(source_host(url))
                if publisher in origins:
                    continue
                origins.add(publisher)
                person['identity_sources'].append(url)
                person['source_kinds']=sorted(set(person['source_kinds'])|{'employer'})
                person['publisher_count']+=1
                person['evidence_score']=min(100,person['evidence_score']+12)
                person['identity']['explanation'].append('prior_employer_evidence')
                person['employer_evidence'].append(dict(format='employer_graph',source=url,match='exact'))
        survivors.append(person)
    return survivors


def concept(matcher, title):
    if not title or len(title)>120:
        return None
    match=matcher.classify(title)
    if not match['match']:
        return None
    return match.get('concept') or 'custom:'+normalized(title)


def current_pages(pages):
    """Keep dated publications out of every current directory/channel extractor."""
    from bs4 import BeautifulSoup
    from .employer_mentions import article_date
    for page in pages:
        if 'html' in page and re.search(r'article:published_time|press release',page['html'],re.I):
            if article_date(BeautifulSoup(page['html'],'html.parser')):
                continue
        yield page


LD_JSON=re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>',re.I|re.S)


def structured_people(html,url,company,reviewed,options):
    """schema.org Person in JSON-LD: name and jobTitle, worksFor must not name another employer."""
    import json
    from .employer_identity import TARGET, EmployerIdentity
    from .profile_recovery import clean_name
    from .titles import linkedin_reference
    identity=EmployerIdentity(company,reviewed)
    def walk(node):
        if isinstance(node,list):
            for item in node[:200]:
                yield from walk(item)
        elif isinstance(node,dict):
            kind=node.get('@type')
            kinds=kind if isinstance(kind,list) else [kind]
            if 'Person' in kinds:
                yield node
            for key in ('@graph','employee','member','founder','employees','members'):
                if key in node:
                    yield from walk(node[key])
    seen=set()
    for block in LD_JSON.findall(html)[:20]:
        try:
            data=json.loads(block)
        except ValueError:
            continue
        for person in walk(data):
            name,title=person.get('name'),person.get('jobTitle')
            if not isinstance(name,str) or not isinstance(title,str):
                continue
            works=person.get('worksFor')
            works=works.get('name') if isinstance(works,dict) else works
            if isinstance(works,str) and works.strip() and identity.match(works) not in TARGET:
                continue
            name=clean_name(re.sub(r'^(?:Dr|Mr|Ms|Mrs|Prof)\.?\s+','',name.strip(),flags=re.I))
            key=concept(options.matcher,title) if name else None
            if not key or (name,key) in seen:
                continue
            seen.add((name,key))
            links=person.get('sameAs') or []
            links=[links] if isinstance(links,str) else links
            profile=next((linkedin_reference(l) for l in links if isinstance(l,str) and linkedin_reference(l)),'')
            yield dict(name=name,title=title.strip(),concept=key,url=profile,start='',
                       site_source=url,rank=100,evidence='')


def employer_records(pages,domain,company,reviewed,options,review):
    """Supplied pages only. Keep the date and source of non-current observations."""
    from .contact_documents import parse_text_records
    from .employer_mentions import mentions
    from .profile_recovery import source_host, clean_name
    from .titles import CONCEPTS
    for page in pages:
        url=page['url']
        if source_host(url)!=domain or domain=='linktr.ee':
            continue
        if 'html' in page:
            yield from structured_people(page['html'],url,company,reviewed,options)
            for m in mentions(page,company,resolve=lambda title:concept(options.matcher,title)):
                if m['kind']!='card' or m['published']:
                    review.append(dict(**m, source=url, review='dated_or_narrative_mention'))
                    continue
                name=clean_name(re.sub(r'^(?:Dr|Mr|Ms|Mrs|Prof)\.?\s+', '',m['name'],flags=re.I))
                if not name:
                    continue
                yield dict(name=name,title=m['title'],concept=m['concept'],url=m['profile'] or '',
                           start='',site_source=url,rank=100,evidence='')
        elif 'excerpt' in page:
            entries = parse_text_records([(url,page['excerpt'])], domain,company,
                         list(CONCEPTS),'equivalent',options.titles,reviewed)
            for entry in entries:
                key=concept(options.matcher,entry['title'])
                if key:
                    yield dict(name=entry['name'],title=entry['title'],concept=key,url=entry['linkedin'] or '',
                               start='',site_source=url,site_email=entry['email'] or '',rank=100,evidence='')


def decode_pages(pages,company,domain):
    """Decode bounded PDF snapshots with KLI's sandbox. No supplied file paths."""
    import base64
    from .contact_documents import pdf_blocks
    from .document_sandbox import MAX_INPUT
    from .find_contacts import validate
    if not isinstance(pages,list) or len(pages)>8:
        raise ValueError('Expected up to eight documents')
    decoded=[]
    for page in pages:
        if isinstance(page,dict) and set(page)=={'url','pdf_base64'}:
            validate(company,domain,[dict(url=page['url'],excerpt='')])
            text=page['pdf_base64']
            if not isinstance(text,str) or len(text)>4*((MAX_INPUT+2)//3):
                raise ValueError('Oversized PDF')
            raw=base64.b64decode(text,validate=True)
            if not raw.startswith(b'%PDF-'):
                raise ValueError('Invalid PDF snapshot')
            page=dict(url=page['url'],excerpt='\n\n'.join(content for _,content in pdf_blocks(raw)))
        decoded.append(page)
    validate(company,domain,decoded)
    return decoded
