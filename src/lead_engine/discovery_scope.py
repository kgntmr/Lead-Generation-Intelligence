"""Versioned, explicitly approved publisher scopes for bounded source discovery.

A scope is authorization for a small set of paths on ONE reviewed HTTPS host.
Discovery cannot extend that scope, approve a new host, or fetch profile sites.
"""
from urllib.parse import urljoin,urlsplit
import json,re
from sqlalchemy import Table,Column,Text,ForeignKey,select
from .store import m
from .acquisition import checked_url,MAX_BYTES

scopes=Table('professional_discovery_scopes',m,
    Column('policy_id',ForeignKey('source_policies.id'),primary_key=True),
    Column('scope_json',Text,nullable=False))
USER_AGENT='KomodoWorks-Research'
BLOCKED_SEGMENTS={'login','signin','sign-in','account','accounts','auth','oauth','private','admin','wp-admin','checkout','cart','search','api','user','users','members','register'}
RELEVANT=re.compile(r'leadership|management|executive|director|team|about|appointment|annual|report|news|media|contact|company|sitemap|\.(?:pdf|docx|pptx|csv|txt)$',re.I)

def clean_url(value):
    p=checked_url(value)
    if len(value)>1800 or p.query or p.fragment or p.hostname.endswith('.') or p.port not in (None,443):raise PermissionError('Unapproved URL components')
    path=p.path or '/'
    if '%' in path or '//' in path or not re.fullmatch(r'/[A-Za-z0-9._~/-]*',path) or any(x in ('.','..') for x in path.split('/')):raise PermissionError('Unsafe path')
    if set(x.casefold() for x in path.split('/'))&BLOCKED_SEGMENTS:raise PermissionError('Non-public research path')
    if p.hostname=='linkedin.com' or p.hostname.endswith('.linkedin.com'):raise PermissionError('Profile-site fetching prohibited')
    return 'https://'+p.hostname+path

def family(seed):
    return urlsplit(clean_url(seed)).hostname.removeprefix('www.')

def path_match(path,prefix):
    return prefix=='/' or path==prefix.rstrip('/') or path.startswith(prefix.rstrip('/')+'/')

def in_scope(seed,scope,url):
    try:
        cleaned=clean_url(url)
        if scope is None:return cleaned==clean_url(seed)
        p=urlsplit(cleaned)
        return p.hostname==urlsplit(clean_url(seed)).hostname and any(path_match(p.path,x) for x in scope['paths'])
    except (ValueError,TypeError,PermissionError,AttributeError,KeyError):return False

def validate(seed,raw,domain,website_domains=()):
    seed=clean_url(seed)
    host=urlsplit(seed).hostname
    official_hosts={domain,'www.'+domain}|{h for d in website_domains for h in (d,'www.'+d)}
    if raw is None:
        if host not in official_hosts:raise PermissionError('Third-party publisher requires explicit scope approval')
        return None
    if not isinstance(raw,dict) or set(raw)!={'publisher_kind','paths','max_documents'}:raise ValueError('Invalid discovery scope fields')
    kind=raw['publisher_kind'];paths=raw['paths'];maximum=raw['max_documents']
    if kind not in {'first_party','third_party'} or (kind=='first_party')!=(host in official_hosts):raise PermissionError('Publisher relationship mismatch')
    if type(maximum) is not int or not 1<=maximum<=5 or not isinstance(paths,list) or not 1<=len(paths)<=12:raise ValueError('Invalid discovery budget')
    normal=[]
    for path in paths:
        if not isinstance(path,str) or not path.startswith('/') or path=='/':raise PermissionError('Explicit path prefixes required; whole-site scope prohibited')
        p=urlsplit(clean_url('https://'+host+path))
        normal.append(p.path.rstrip('/'))
    scope={'publisher_kind':kind,'paths':sorted(set(normal)),'max_documents':maximum}
    if not in_scope(seed,scope,seed):raise PermissionError('Seed outside approved scope')
    return scope

def validate_fields(seed,raw,domain,website_domains,fields):
    # Company-only identity discovery may research an explicitly reviewed
    # publisher before any employer domain is known. Its scope grants no
    # authority to collect a person's email, role, profile or phone.
    if fields=={'company_identity_discovery'}:
        seed=clean_url(seed)
        if domain!=urlsplit(seed).hostname.removeprefix('www.'):raise PermissionError('Identity publisher binding mismatch')
        if raw is None:return None
        return validate(seed,raw,'',())
    return validate(seed,raw,domain,website_domains)

def read_scope(c,policy_id):
    value=c.execute(select(scopes.c.scope_json).where(scopes.c.policy_id==policy_id)).scalar_one_or_none()
    return json.loads(value) if value else None

def document_locator(url,locator):
    return clean_url(url)+' :: '+locator

def split_locator(locator):
    if isinstance(locator,str) and locator.startswith('https://') and ' :: ' in locator:
        url,local=locator.split(' :: ',1)
        return url,local
    return None,locator

def permitted_links(raw,seed,scope,base):
    """Read only visible hyperlink and sitemap references; no browser execution."""
    from bs4 import BeautifulSoup
    from .public_document import kind
    if len(raw)>MAX_BYTES or kind(raw)!='html':return []
    soup=BeautifulSoup(raw,'html.parser')
    links=[]
    for a in soup.select('a[href]')[:1500]:
        href=a.get('href');label=a.get_text(' ',strip=True)[:300]
        if isinstance(href,str) and RELEVANT.search(href+' '+label):links.append(href)
    for loc in soup.select('url > loc, sitemap > loc')[:1500]:
        value=loc.get_text(strip=True)
        if RELEVANT.search(value):links.append(value)
    out=set()
    for href in links:
        try:
            url=clean_url(urljoin(base,href))
            if in_scope(seed,scope,url):out.add(url)
        except (ValueError,TypeError,PermissionError):continue
    return sorted(out,key=lambda u:(not bool(re.search(r'team|leadership|management|director|appointment|annual|report',u,re.I)),u))

def crawl(seed,scope,get,*,preferred=()):
    """Finite traversal with a fresh robots check; get must enforce persistent budgets.

    An exact prior approval keeps its original one-document behaviour. A scoped
    approval permits only same-host, explicit-prefix paths and bounded traversal.
    """
    seed=clean_url(seed)
    if scope is None:
        raw,meta=get(seed)
        return ([(seed,raw)] if raw is not None else []),0
    from protego import Protego
    root='https://'+urlsplit(seed).hostname+'/robots.txt'
    raw,_=get(root)
    if raw is None or len(raw)>500000:raise PermissionError('Robots policy unavailable')
    try:
        rules=raw.decode('utf-8-sig')
        if '<html' in rules[:500].casefold() or '\x00' in rules:raise ValueError('Invalid robots document')
        robot=Protego.parse(rules)
    except (ValueError,UnicodeError):raise PermissionError('Robots policy invalid') from None
    order={url:i for i,url in enumerate(preferred)}
    todo=[seed];seen=set();docs=[];failures=0
    while todo and len(seen)<scope['max_documents']:
        url=todo.pop(0)
        if url in seen or not in_scope(seed,scope,url):continue
        seen.add(url)
        if not robot.can_fetch(url,USER_AGENT):
            if url==seed:raise PermissionError('Seed disallowed by robots policy')
            failures+=1;continue
        try:raw,_=get(url)
        except PermissionError:
            if url==seed:raise
            failures+=1;continue
        except (OSError,ValueError,TimeoutError):
            if url==seed:raise
            failures+=1;continue
        if raw is None:continue
        docs.append((url,raw))
        for link in permitted_links(raw,seed,scope,url):
            if link not in seen and link not in todo:todo.append(link)
        if order:todo.sort(key=lambda u:order.get(u,len(preferred)))
        if len(todo)>100:todo=todo[:100]
    return docs,failures

def reviewed_websites(c,company_id):
    """Website ownership is a separate reviewed claim, never a mail-domain guess."""
    from .store import claims,sources,snapshots
    from .professional import fresh
    from .mail_routing import valid_domain
    q=select(claims,sources.c.approved_local).join(snapshots,snapshots.c.id==claims.c.snapshot_id).join(sources,sources.c.id==snapshots.c.source_id).where(claims.c.subject_id==company_id,claims.c.object_id.is_(None),claims.c.predicate=='website_domain',claims.c.status=='accepted').limit(20)
    sites={d for r in c.execute(q).mappings() if fresh(r) and r['approved_local'] and (d:=valid_domain(json.loads(r['value_json'])))}
    from .company_identity import reviewed_observations
    sites.update(v['website_domain'] for v,_ in reviewed_observations(c,company_id) if v.get('website_domain') and v['identity_basis']=='registration_and_name')
    return sites
