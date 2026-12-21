"""P2 integration of existing graph context and approved publisher evidence.

No new contact collection, model payloads, providers, graph writes or person
identifiers. The owner sees aggregate existing coverage, not contact values.
"""
import hashlib
import json
from datetime import date
from bs4 import BeautifulSoup
from sqlalchemy import and_, func, select, or_
from . import market_research_store as market, sales_store as s
from .sales_import import ACTIVE, BAD
from .titles import normalized
from .email_patterns import person_token

ARTICLE_TYPES={'Article','NewsArticle','Report','BlogPosting','ScholarlyArticle'}
COMPANY_RELATIONS={'company_relationship','documented_project','subsidiary','association_member','erp_partner',
                   'parent_company','group_member_of','distributor','supplier','acquired_by','commercial_partner','group_membership'}

def publications(raw,url):
    """Typed corporate subjects of dated articles on exact approved publishers.

    Never interpret author, Person, article body, free text, search snippets,
    or a publication's date as the measurement date of a numeric claim.
    """
    from . import studio_web as web
    if len(raw)>web.MAX_PAGE:return []
    out=[]
    digest=hashlib.sha256(raw).hexdigest()
    for script in BeautifulSoup(raw,'html.parser').select('script[type="application/ld+json"]')[:20]:
        text=script.string or ''
        if len(text)>100_000:continue
        try:value=json.loads(text)
        except (ValueError,RecursionError):continue
        top=value if isinstance(value,list) else [value]
        for item in top[:50]:
            if not isinstance(item,dict):continue
            graph=item.get('@graph',[])
            pool=[item]+(graph[:50] if isinstance(graph,list) else [])
            for article in pool:
                if not isinstance(article,dict) or not isinstance(article.get('@type'),str) or article['@type'] not in ARTICLE_TYPES:continue
                published=article.get('datePublished')
                try:
                    if not isinstance(published,str) or len(published)>40:continue
                    period=date.fromisoformat(published[:10])
                    if period>date.today():continue
                except ValueError:continue
                subjects=article.get('about',[])
                if isinstance(subjects,dict):subjects=[subjects]
                if not isinstance(subjects,list):continue
                for org in subjects[:20]:
                    if not isinstance(org,dict) or not isinstance(org.get('@type'),str) or org['@type'] not in web.ORG_TYPES:continue
                    name=org.get('name')
                    if not isinstance(name,str) or not web.COMPANY_NAME.fullmatch(name) or not web.name_key(name):continue
                    try:site=web.clean_url(org['url'])
                    except (ValueError,TypeError,KeyError,AttributeError,PermissionError):continue
                    if web.origin(site)==web.origin(url):continue
                    facts=[]
                    employee=web.numbers(org.get('numberOfEmployees'),1_000_000)
                    revenue=org.get('annualRevenue')
                    turnover=web.numbers(revenue,10**12) if isinstance(revenue,dict) and revenue.get('currency')=='EUR' else None
                    for field,bounds in [('employees',employee),('revenue_eur',turnover)]:
                        if bounds:
                            facts.append({'field':field,'low':bounds[0],'high':bounds[1],'method':'dated_publisher_organization',
                                'source':url,'sha256':digest,'published':period.isoformat(),'period':'unknown',
                                'historical_context':True,'conflict':False,'differs_from_graph':False})
                    candidate={'company':name,'website':site,'source':url,'sha256':digest,
                               'published':period.isoformat(),'status':'unresolved_company_candidate','context_facts':facts}
                    if candidate not in out:out.append(candidate)
                    if len(out)>=20:return out
    return out

def graph_context(c,ident,version):
    """Existing graph evidence and eligible direct-channel counts only.

    Observed roles may be provisional; no identities or channels are exported.
    Recompute on read so a subsequently blocked person cannot contribute.
    """
    from .sales_graph import eligible
    rc=market.claims;n=market.nodes
    blocks=select(s.blocks.c.id)
    roles=c.execute(select(rc.c.subject_id,rc.c.payload_json,rc.c.basis,rc.c.status,n.c.label).join(n,n.c.id==rc.c.subject_id).where(
        rc.c.version==version,rc.c.object_id==ident,rc.c.predicate=='candidate_role',
        rc.c.status.in_(ACTIVE),n.c.version==version,n.c.kind=='research_person',~n.c.id.in_(blocks))).mappings()
    observed=set();pending=set();historical=set();conflicting=set();names={};titles={}
    for r in roles:
        try:
            v=json.loads(json.loads(r['payload_json'])['value_json'])
            if not isinstance(v,dict):continue
            if r['basis']=='historical':historical.add(r['subject_id']);continue
            if r['basis']=='conflicting' or BAD.search(str(v.get('caveat',''))):conflicting.add(r['subject_id']);continue
            if r['basis'] not in ('observed','corroborated'):continue
            pid=r['subject_id']
            title=v.get('title') or v.get('reported')
            if not isinstance(title,str) or not normalized(title):continue
            key=person_token(r['label'])
            if not key:conflicting.add(pid);continue
            names.setdefault(key,set()).add(pid)
            titles.setdefault(pid,set()).add(normalized(title))
            (pending if r['status']=='pending' else observed).add(pid)
        except (ValueError,TypeError,KeyError):continue
    # Same-name distinct identities or competing current titles are review
    # blockers, not a basis for a merge or assigning a contact by proximity.
    for ids in names.values():
        if len(ids)>1:conflicting.update(ids)
    conflicting.update(pid for pid,values in titles.items() if len(values)>1)
    observed-=conflicting;pending-=observed|conflicting
    attributable=observed|pending
    e=eligible()
    channels=dict(c.execute(select(e.c.channel,func.count(func.distinct(e.c.person_id))).where(e.c.account_id==ident,e.c.person_id.in_(attributable),e.c.id.in_(select(s.contacts.c.id).where(s.contacts.c.source_version==version))).group_by(e.c.channel)).all())
    # Fallbacks remain company-level observations; never report their values.
    fallbacks=set(c.execute(select(rc.c.predicate).where(rc.c.version==version,rc.c.subject_id==ident,
        rc.c.object_id.is_(None),rc.c.predicate.in_(('office_phone','department_phone','general_inbox')),
        rc.c.status.in_(ACTIVE),rc.c.basis.in_(('observed','corroborated')))).scalars())
    companies=select(n.c.id).where(n.c.version==version,n.c.kind=='research_company')
    relationship_count=c.execute(select(func.count(func.distinct(rc.c.id))).where(rc.c.version==version,
        or_(rc.c.subject_id==ident,rc.c.object_id==ident),rc.c.relation_kind.in_(COMPANY_RELATIONS),
        rc.c.status.in_(ACTIVE),rc.c.basis.in_(('observed','corroborated')),~rc.c.subject_id.in_(blocks),~rc.c.object_id.in_(blocks),rc.c.subject_id.in_(companies),rc.c.object_id.in_(companies))).scalar_one()
    account_review_available=c.execute(select(s.accounts.c.id).where(s.accounts.c.id==ident,s.accounts.c.active.is_(True))).first() is not None
    from .studio_p3 import coverage
    contact_coverage=coverage(c,ident,version,attributable,conflicting)
    return {'contact_evidence_coverage':contact_coverage,'account_review_available':account_review_available,'graph_version':version,'observed_role_people':len(observed),'pending_role_people':len(pending),'historical_role_people':len(historical),
            'conflicting_role_people':len(conflicting),'eligible_direct_people_by_channel':{k:channels.get(k,0) for k in ('mobile','email','office')},
            'company_fallback_types':sorted(fallbacks),'existing_company_relationship_claims':relationship_count,
            'new_contact_discovery':False,
            'identity_review_required':bool(conflicting),
            'professional_evidence_action':'review_identity_conflicts' if conflicting else 'review_existing_role_and_channel_evidence' if attributable else 'use_existing_authorized_research_workflow'}

def prioritize(rows,recent_hosts,limit):
    """Prioritise eligible unvisited sites and missing numeric evidence in the
    bounded rotation window; tie-break by original rotation order."""
    from . import studio_web as web
    def score(row):
        site=row.get('website')
        available=bool(site and web.origin(site) not in recent_hosts)
        missing=sum(not any(x is not None for x in row['existing'].get(k,[])) for k in ('employees','revenue_eur'))
        return (-int(available),-missing)
    return sorted(rows,key=score)[:limit]

def source_order(urls,receipts):
    """Prioritise untried exact approved sources, then observed yield per
    request. Never increase the approval's URL set or network budget."""
    stats={}
    for receipt in receipts:
        for attempt in receipt.get('directory_sources',[]):
            url=attempt.get('requested_source',attempt.get('source'))
            if url not in urls:continue
            n=attempt.get('candidates',0)
            cost=attempt.get('fetches',1)
            if type(n) is not int or not 0<=n<=40 or type(cost) is not int or not 0<=cost<=18:continue
            count,requests=stats.get(url,(0,0))
            stats[url]=(count+n,requests+max(1,cost))
    return sorted(urls,key=lambda u:(u in stats,-stats.get(u,(0,1))[0]/stats.get(u,(0,1))[1]))

RELATION_FIELDS={'parentOrganization':'parent_company','subOrganization':'subsidiary'}

def relationship_proposals(org,source,digest):
    """Explicit structured corporate relationships, never person relations."""
    from . import studio_web as web
    out=[]
    for field,kind in RELATION_FIELDS.items():
        targets=org.get(field,[])
        if isinstance(targets,dict):targets=[targets]
        if not isinstance(targets,list):continue
        for target in targets[:10]:
            if not isinstance(target,dict) or not isinstance(target.get('@type'),str) or target['@type'] not in web.ORG_TYPES:continue
            name=target.get('name')
            if not isinstance(name,str) or not web.COMPANY_NAME.fullmatch(name) or not web.name_key(name):continue
            try:website=web.clean_url(target['url'])
            except (ValueError,TypeError,KeyError,AttributeError,PermissionError):continue
            item={'field':'company_relationship','relationship':kind,'counterparty_name':name,
                  'counterparty_website':website,'method':'organization.'+field,'source':source,'sha256':digest,
                  'period':'unknown','conflict':False,'differs_from_graph':False}
            if item not in out:out.append(item)
    return out

def resolve_relationship(c,subject,fact,version):
    """Only a unique existing company with matching name AND self-attributed
    domain can be reviewed. No unknown or blocked counterparty is persisted."""
    from . import studio_web as web
    n=market.nodes
    matches=[]
    for r in c.execute(select(n.c.id,n.c.label).where(n.c.version==version,n.c.kind=='research_company')).mappings():
        if r['id']==subject or web.name_key(r['label'])!=web.name_key(fact['counterparty_name']):continue
        site=web.website(c,r['id'],version)
        if site and web.origin(site)==web.origin(fact['counterparty_website']):matches.append(r['id'])
    if len(matches)!=1:return None
    target=matches[0]
    if c.execute(select(s.blocks.c.id).where(s.blocks.c.id==target)).first():return None
    # Existing relation is distinct from a genuinely new proposed edge.
    rc=market.claims
    inverse={'parent_company':'subsidiary','subsidiary':'parent_company'}[fact['relationship']]
    known=c.execute(select(rc.c.id).where(rc.c.version==version,rc.c.status.in_(ACTIVE),rc.c.basis.in_(('observed','corroborated')),
        or_(and_(rc.c.subject_id==subject,rc.c.object_id==target,rc.c.relation_kind==fact['relationship']),
            and_(rc.c.subject_id==target,rc.c.object_id==subject,rc.c.relation_kind==inverse)))).first()
    return fact|{'counterparty_id':target,'existing_relationship':known is not None}
