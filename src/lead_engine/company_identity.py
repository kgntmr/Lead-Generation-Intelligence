"""Reviewed corporate identity evidence, separate from mail-domain ownership.

A source can propose an alias, website or group relationship, but only an
explicitly reviewed observation can establish a company identity. Group
relationships never imply that the parent domain is usable by a subsidiary.
"""
import json,re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from sqlalchemy import select
from .store import claims,entities,legal_name
from .professional import fresh
from .discovery_scope import clean_url
from .mail_routing import valid_domain

TYPES={'Organization','Corporation','LocalBusiness'}
def organization_objects(soup):
    for i,tag in enumerate(soup.select('script[type="application/ld+json"]')[:30]):
        try:obj=json.loads(tag.string or tag.get_text())
        except (ValueError,TypeError):continue
        queue=list(obj[:100]) if isinstance(obj,list) else [obj]
        for j,o in enumerate(list(queue[:100])):
            if isinstance(o,dict) and isinstance(o.get('@graph'),list):queue.extend(o['@graph'][:100])
        for j,o in enumerate(queue[:200]):
            if isinstance(o,dict) and isinstance(o.get('@type'),str) and o['@type'] in TYPES:
                yield o,f'JSON-LD[{i}].Organization[{j}]'

def cro_id(o):
    """Only explicit CRO/company-registration identifier fields; not VAT IDs."""
    raw=o.get('identifier')
    vals=raw[:10] if isinstance(raw,list) else [raw]
    found=set()
    for v in vals:
        if not isinstance(v,dict):continue
        label=str(v.get('propertyID','')).casefold().strip()
        if label not in {'cro','cro number','company registration number','irish company registration number'}:continue
        num=str(v.get('value','')).strip()
        if re.fullmatch(r'[0-9]{1,10}',num):found.add(num)
    return next(iter(found)) if len(found)==1 else None

def trading_notices(soup,company_name,registration):
    """Only explicit declarations with a matching registration in the same block."""
    if not registration or not re.fullmatch(r'\d{1,10}',registration):
        return
    for t in soup.select('style,script,noscript,template,iframe,[hidden],[aria-hidden=true]'):
        t.decompose()
    for i,tag in enumerate(soup.select('p,li,address,footer')[:500]):
        line=' '.join(tag.get_text(' ',strip=True).split())
        if len(line)>360 or re.search(r'\b(former|formerly|previously|parent|subsidiary|ceased|until)\b',line,re.I):
            continue
        match=re.fullmatch(
            r'(.{2,150}?)\s+(trading as|t/a|is (?:a |the )?trading name of)\s+(.{2,150}?)'
            r'[,.; ]+(?:CRO|company registration)(?: number| no\.?)?[: #]+(\d{1,10})\.?',line,re.I)
        if not match or match[4]!=registration:
            continue
        company,alias=(match[3],match[1]) if match[2].lower().startswith('is') else (match[1],match[3])
        if (legal_name(company)!=legal_name(company_name) or not legal_name(alias)
                or legal_name(alias)==legal_name(company_name)
                or not re.fullmatch(r"[\w &.'’()-]{2,100}",alias)
                or re.search(r'\b(trading|registered|copyright|registration|CRO)\b',alias,re.I)):
            continue
        yield ('company_identity_observation',dict(identity_basis='registration_and_name',
               registered_name=company_name,cro_registration=registration,aliases=[alias],
               website_url=None,website_domain=None,canonical_url=None,website_conflict_candidate=None,
               relationships=[]),f'HTML trading notice {i+1}')


def identity_observations(raw,company_name,registration=None):
    if raw.startswith(b'%PDF-'):return []
    soup=BeautifulSoup(raw,'html.parser');out=[]
    canonical=set()
    for link in soup.select('link[rel="canonical"][href]')[:5]:
        try:canonical.add(clean_url(link['href']))
        except (ValueError,TypeError,PermissionError):continue
    for o,loc in organization_objects(soup):
        names=[o.get(k) for k in ('name','legalName') if isinstance(o.get(k),str)]
        if not any(legal_name(x)==legal_name(company_name) for x in names):continue
        number=cro_id(o)
        if registration and number and number!=registration:continue
        aliases=o.get('alternateName',[])
        aliases=[aliases] if isinstance(aliases,str) else aliases if isinstance(aliases,list) else []
        names.extend(aliases[:10])
        aliases=sorted({x.strip() for x in names if isinstance(x,str) and 2<=len(x.strip())<=200 and not re.search(r'[\r\n<>@]',x) and legal_name(x)!=legal_name(company_name)})
        site=None
        if isinstance(o.get('url'),str):
            try:site=clean_url(o['url'])
            except (ValueError,PermissionError):pass
        conflict_url=None
        if site and canonical and any(urlsplit(x).hostname.removeprefix('www.')!=urlsplit(site).hostname.removeprefix('www.') for x in canonical):
            conflict_url=site;site=None
        relations=[]
        for field,kind in [('parentOrganization','subsidiary_of'),('subOrganization','parent_of')]:
            vals=o.get(field,[]);vals=vals[:10] if isinstance(vals,list) else [vals]
            for v in vals:
                if not isinstance(v,dict) or not isinstance(v.get('name'),str) or not 2<=len(v['name'])<=200:continue
                if re.search(r'[\r\n<>@]',v['name']):continue
                rel={'kind':kind,'name':v['name'],'cro_registration':cro_id(v)}
                relations.append(rel)
        if not (aliases or site or relations or number):continue
        value={'identity_basis':'registration_and_name' if registration and number==registration else 'exact_name',
               'registered_name':company_name,'cro_registration':number,'aliases':aliases,
               'website_url':site,'website_domain':urlsplit(site).hostname.removeprefix('www.') if site else None,
               'canonical_url':next(iter(canonical)) if len(canonical)==1 else None,'website_conflict_candidate':conflict_url,'relationships':relations}
        out.append(('company_identity_observation',value,loc))
    out.extend(trading_notices(soup,company_name,registration))
    return out[:10]

def validate_observation(value,company):
    if not isinstance(value,dict) or value.get('identity_basis') not in {'registration_and_name','exact_name'} or legal_name(value.get('registered_name',''))!=legal_name(company['label']):
        raise ValueError('Corporate identity evidence mismatch')
    number=value.get('cro_registration')
    expected=(company['native_id'] or '').removeprefix('CRO:') if (company['native_id'] or '').startswith('CRO:') else None
    if number is not None and (not isinstance(number,str) or not re.fullmatch(r'[0-9]{1,10}',number) or (expected and number!=expected)):raise ValueError('Conflicting company registration')
    if value['identity_basis']=='registration_and_name' and (not expected or number!=expected):raise ValueError('Registration evidence required')
    if value.get('website_url'):
        host=urlsplit(clean_url(value['website_url'])).hostname.removeprefix('www.')
        if valid_domain(host)!=host or host!=value.get('website_domain'):raise ValueError('Website evidence mismatch')
    elif value.get('website_domain'):raise ValueError('Website URL evidence required')
    if value.get('canonical_url'):clean_url(value['canonical_url'])
    if value.get('website_conflict_candidate'):clean_url(value['website_conflict_candidate'])
    aliases=value.get('aliases',[])
    if not isinstance(aliases,list) or len(aliases)>12 or any(not isinstance(x,str) or not 2<=len(x)<=200 or re.search(r'[\r\n<>@]',x) for x in aliases):raise ValueError('Invalid corporate aliases')
    rels=value.get('relationships',[])
    if not isinstance(rels,list) or len(rels)>20:raise ValueError('Invalid corporate relationships')
    for r in rels:
        if not isinstance(r,dict) or r.get('kind') not in {'subsidiary_of','parent_of'} or not isinstance(r.get('name'),str) or not 2<=len(r['name'])<=200 or re.search(r'[\r\n<>@]',r['name']):raise ValueError('Invalid corporate relationship')
        if r.get('cro_registration') is not None and not re.fullmatch(r'[0-9]{1,10}',str(r['cro_registration'])):raise ValueError('Invalid related registration')
    return value

def reviewed_observations(c,company_id):
    from .contact_policy import claim_allowed
    company=c.execute(select(entities).where(entities.c.id==company_id,entities.c.kind=='legal_entity')).mappings().first()
    if not company:return []
    out=[]
    q=select(claims).where(claims.c.subject_id==company_id,claims.c.object_id.is_(None),claims.c.predicate=='company_identity_observation',claims.c.status=='accepted').limit(50)
    for r in c.execute(q).mappings():
        if not fresh(r) or not claim_allowed(c,r):continue
        try:v=validate_observation(json.loads(r['value_json']),company)
        except (ValueError,TypeError,PermissionError):continue
        out.append((v,dict(r)))
    return out

def reviewed_aliases(c,company_id):
    out=[]
    for alias in sorted({alias for v,_ in reviewed_observations(c,company_id) if v['identity_basis']=='registration_and_name' for alias in v['aliases']}):
        if c.execute(select(entities.c.id).where(entities.c.kind=='legal_entity',entities.c.id!=company_id,entities.c.name_key==legal_name(alias))).first():continue
        out.append(alias)
    return out

def corporate_context(store,c,company_id):
    from .email_intelligence import evidence
    out=[]
    for val,row in reviewed_observations(c,company_id):
        relations=[]
        for rel in val['relationships']:
            related=None
            if rel['cro_registration']:
                related=c.execute(select(entities).where(entities.c.kind=='legal_entity',entities.c.native_id=='CRO:'+rel['cro_registration'])).mappings().first()
                if related and (legal_name(related['label'])!=legal_name(rel['name']) or store.blocked(c,related['id']) or related['id']==company_id):related=None
            relations.append({**rel,'related_company_id':related['id'] if related else None,'resolution_status':'exact_registered_entity' if related else 'unresolved'})
        out.append({**val,'relationships':relations,'evidence':evidence(c,row),'confidence':'reviewed_corporate_observation'})
    return out
