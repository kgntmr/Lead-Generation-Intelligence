"""Review-only links between employer-scoped candidates. Never grant a merge."""
from datetime import date
import re
from .research_evidence import person_key
from .titles import CONCEPTS, match_title


def variants(people):
    from .title_match import _ratio as ratio
    proposals=[]
    for i,one in enumerate(people[:100]):
        a=person_key(one['name'])
        for two in people[i+1:100]:
            b=person_key(two['name'])
            if a==b or one['concept']!=two['concept'] or not a or not b:
                continue
            if one['title'].casefold().startswith('group ')!=two['title'].casefold().startswith('group '):
                continue
            score=ratio(''.join(a),''.join(b))
            if a[0]==b[0] and a[-1]==b[-1]:
                score=max(score,95)
            if score>=90 and a[0][:1]==b[0][:1]:
                proposals.append(dict(names=[one['name'],two['name']],similarity=round(score,1),
                     role=one['concept'],review='possible_variant'))
    return sorted(proposals,key=lambda pair:-pair['similarity'])[:20]


def conflicts(person,results,companies):
    """Flag explicit dated departures tied to the same person AND employer."""
    name=re.escape(person['name'])
    employers='|'.join(map(re.escape,companies))
    pattern=re.compile(r'(?<!\w)'+name+r'\s+(?:has\s+)?(?:left|departed from|resigned from)\s+'
                       r'(?:'+employers+r')\s+on\s+(\d{4}-\d\d-\d\d)\b',re.I)
    for result in results:
        for hit in pattern.finditer(result['excerpt'][:20000]):
            try:
                when=date.fromisoformat(hit[1])
            except ValueError:
                continue
            if when<=date.today() and (not person.get('start') or hit[1]>=person['start']):
                return dict(name=person['name'],source=result['url'],departure=hit[1],
                            appointment=person.get('start') or None,review='employment_conflict')


def employer_cards(pages,domain,company,aliases,*,identity=None):
    from .contact_documents import parse_visible,linked_biographies
    from .contact_pages import parse_people
    from .profile_recovery import clean_name, source_host
    from .office_lines import suppress_shared
    from bs4 import BeautifulSoup
    for page in pages:
        if ('html' not in page or source_host(page['url'])!=domain or domain=='linktr.ee'
                or not isinstance(page['html'],str) or len(page['html'])>2_000_000):
            continue
        raw=page['html'].encode()
        args=(raw,domain,company,list(CONCEPTS))
        custom = identity.titles if identity else ()
        records=parse_people(*args,aliases=aliases,custom=custom)
        records.extend(linked_biographies(raw,domain,list(CONCEPTS),custom=custom,employers=(company,*aliases)))
        records.extend(parse_visible(*args,first_party=True,aliases=aliases,custom=custom))
        if any(r.get('phone') for r in records):
            suppress_shared(records,BeautifulSoup(raw,'html.parser').get_text(' ',strip=True))
        for r in records[:40]:
            name=clean_name(r['name'])
            match=match_title(r['title'],list(CONCEPTS))
            role=match['concept'] if match else None
            if identity:
                from .reconcile_v2 import concept
                role=concept(identity.matcher,r['title'])
            if name and role:
                yield dict(name=name,title=r['title'],concept=role,url=r['linkedin'] or '',
                           start='',site_source=page['url'],site_email=r['email'] or '',
                           site_phone=r['phone'] or '',phone_source=page['url'],rank=100,
                           evidence=name+' — '+r['title'])


def current_aliases(store,company_id,company,domain):
    from sqlalchemy import select
    from .store import entities,legal_name
    from .company_identity import reviewed_aliases
    from .discovery_scope import reviewed_websites
    with store.engine.connect() as c:
        label=c.execute(select(entities.c.label).where(entities.c.id==company_id,
                        entities.c.kind=='legal_entity')).scalar_one_or_none()
        if (not label or store.blocked(c,company_id) or legal_name(label)!=legal_name(company)
                or domain not in reviewed_websites(c,company_id)):
            raise PermissionError('Employer and website must match a reviewed company')
        return tuple(v for v in reviewed_aliases(c,company_id)
                     if re.fullmatch(r"[\w &.,'’()-]{2,100}",v))[:5]
