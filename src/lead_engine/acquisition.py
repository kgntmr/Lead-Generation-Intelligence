"""Approved exact URLs only. No redirects, proxies, browser subresources or compressed bodies."""
from dataclasses import dataclass
from urllib.parse import urlsplit
from datetime import datetime, timezone
import socket, ssl, http.client, ipaddress, json, hashlib, re, time
from bs4 import BeautifulSoup
from sqlalchemy import select, update
from .store import sources, snapshots, entities, claims, key
from .production_store import source_policies, jobs, reserve_fetch, fenced, finish, aware, utcnow

MAX_BYTES=10_000_000
ADAPTERS={'company_page','rss','ckan_catalogue','gleif','structured_company'}
FIELD_ALLOW={'company_name','description','event_title','resource_url','legal_id','relationship'}

@dataclass(frozen=True)
class RuntimePolicy:
    live: bool=False
    daily_limit: int=200
    named_contacts: bool=False
    provider_enabled: bool=False

    @classmethod
    def load(cls, path):
        with open(path,encoding='utf-8') as f: p=json.load(f)
        if p.get('schema_version')!='production-proposed-2':raise ValueError('Unsupported policy version')
        if p.get('budget',{}).get('paid_eur_max')!=0 or p.get('budget',{}).get('paid_requests_max')!=0:raise ValueError('Paid acquisition not implemented')
        if p.get('contact',{}).get('smtp_probing') or p.get('contact',{}).get('automatic_outreach'):raise ValueError('Prohibited operation')
        limit=p['budget']['daily_fetch_limit_proposed']
        if type(limit) is not int or not 1<=limit<=200:raise ValueError('Invalid budget')
        # Named automation and external verifier deliberately unavailable in this release.
        if p.get('personal_contact_collection_enabled') or p.get('verification',{}).get('provider_enabled'):raise ValueError('External personal-data activation not implemented')
        return cls(p.get('live_execution_enabled') is True,limit)


def validate_policy(p, runtime, now=None):
    now=now or utcnow()
    if not runtime.live or not p['enabled'] or aware(p['expires_at'])<=now:raise PermissionError('Source policy disabled or expired')
    if p['adapter'] not in ADAPTERS or not all(p.get(x) for x in ('approved_by','licence','purpose')):raise PermissionError('Missing source policy')
    fields=set(json.loads(p['allowed_fields']))
    if not fields or not fields<=FIELD_ALLOW:raise PermissionError('Disallowed source fields')
    if p['interval_seconds']<3600:raise PermissionError('Polling interval too short')
    return fields


class HTTPStatusError(IOError):
    """Non-200 final status (still an IOError for existing callers)."""
    def __init__(self,status):
        super().__init__('Source HTTP failure');self.status=status


class AccessDenied(PermissionError):
    """401, 403, 429 or an unusable redirect (still a PermissionError for existing callers)."""
    def __init__(self,status):
        super().__init__('Access denied, rate limited or redirect');self.status=status


def public_ips(host, resolver=socket.getaddrinfo):
    records=resolver(host,443,type=socket.SOCK_STREAM)
    # IPv4 first: sorting addresses as text could put an IPv6 address first on hosts without IPv6 egress.
    ips=sorted({x[4][0] for x in records},key=lambda x:(':' in x,x))
    if not ips or any(not ipaddress.ip_address(x).is_global or ipaddress.ip_address(x).is_multicast or getattr(ipaddress.ip_address(x),'ipv4_mapped',None) for x in ips):raise PermissionError('Non-public destination')
    return ips


def checked_url(url):
    p=urlsplit(url)
    if p.scheme!='https' or not p.hostname or p.username or p.password or p.fragment or p.port not in (None,443) or any(x in url for x in ('\\','\r','\n','\t')):raise PermissionError('HTTPS exact URL required')
    if not re.fullmatch(r'[A-Za-z0-9.-]+',p.hostname) or '.' not in p.hostname:raise PermissionError('Public DNS hostname required')
    return p


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,ip):
        super().__init__(host,443,timeout=12,context=ssl.create_default_context());self.ip=ip
    def connect(self):
        sock=socket.create_connection((self.ip,443),self.timeout)
        try:self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except BaseException:sock.close();raise


def fetch(p,runtime,*,resolver=socket.getaddrinfo,connection=PinnedHTTPS,max_bytes=MAX_BYTES,deadline=None,timeout=None):
    if type(max_bytes) is not int or not 1<=max_bytes<=MAX_BYTES:raise ValueError('Invalid payload limit')
    if deadline is not None and time.monotonic()>=deadline:raise TimeoutError('Source deadline')
    validate_policy(p,runtime);u=checked_url(p['url']);ip=public_ips(u.hostname,resolver)[0]
    h={'User-Agent':'KomodoWorks-Research/0.2 (approved source polling)','Accept-Encoding':'identity','Accept':'application/json, application/xml, text/html, text/xml, application/pdf, text/plain, text/csv, application/vnd.openxmlformats-officedocument.wordprocessingml.document, application/vnd.openxmlformats-officedocument.presentationml.presentation'}
    if p.get('etag'):h['If-None-Match']=p['etag']
    if p.get('modified'):h['If-Modified-Since']=p['modified']
    client=connection(u.hostname,ip)
    if timeout is not None:client.timeout=timeout
    try:
        client.request('GET',(u.path or '/')+('?' + u.query if u.query else ''),headers=h)
        response=client.getresponse();meta={'etag':response.getheader('ETag'),'modified':response.getheader('Last-Modified')}
        if response.status==304:return None,meta
        if response.status in (301,302,303,307,308) and p.get('record_redirect') is True:
            from urllib.parse import urljoin
            from .discovery_scope import clean_url
            location=response.getheader('Location')
            if not location:raise PermissionError('Missing redirect target')
            target=clean_url(urljoin(p['url'],location))
            host=checked_url(target).hostname
            try:ipaddress.ip_address(host)
            except ValueError:pass
            else:raise PermissionError('Non-domain redirect target')
            if host.endswith(('.internal','.local','.localhost','.invalid')):raise PermissionError('Non-public redirect target')
            return None,{**meta,'redirect_target':target,'redirect_status':response.status}
        if response.status in (401,403,429) or 300<=response.status<400:raise AccessDenied(response.status)
        if response.status!=200:raise HTTPStatusError(response.status)
        if response.getheader('Content-Encoding','identity').lower()!='identity':raise ValueError('Compressed payload rejected')
        size=response.getheader('Content-Length')
        if size and int(size)>max_bytes:raise ValueError('Payload limit')
        if deadline is None:
            raw=response.read(max_bytes+1)
        else:
            body=bytearray()
            while True:
                if time.monotonic()>=deadline:raise TimeoutError('Source deadline')
                part=response.read1(min(65536,max_bytes+1-len(body)))
                if not part:break
                body.extend(part)
                if len(body)>max_bytes:raise ValueError('Payload limit')
            raw=bytes(body)
        if len(raw)>max_bytes:raise ValueError('Payload limit')
        return raw,meta
    finally:client.close()


def parse(raw,adapter):
    """Return minimal typed observations, never execute embedded instructions or follow links."""
    if len(raw)>MAX_BYTES:raise ValueError('Payload limit')
    if adapter=='ckan_catalogue':
        d=json.loads(raw);resources=d['result']['resources'];return [('resource_url',r['url'],f'resources[{i}]') for i,r in enumerate(resources[:200]) if isinstance(r.get('url'),str)]
    if adapter=='gleif':
        d=json.loads(raw);out=[]
        for i,r in enumerate(d['data'][:200]):
            if isinstance(r.get('id'),str):out.append(('legal_id',r['id'],f'data[{i}].id'))
            name=r.get('attributes',{}).get('entity',{}).get('legalName',{}).get('name')
            if isinstance(name,str) and name.strip():out.append(('company_name',name[:300],f'data[{i}].legalName'))
        return out
    if adapter=='rss':
        # HTML parser does not resolve XML external entities.
        soup=BeautifulSoup(raw,'html.parser');return [('event_title',x.get_text(' ',strip=True)[:500],f'item[{i}].title') for i,x in enumerate(soup.select('item > title, entry > title')[:200])]
    if adapter=='company_page':
        soup=BeautifulSoup(raw,'html.parser');title=soup.title.get_text(' ',strip=True) if soup.title else '';desc=soup.find('meta',attrs={'name':'description'});out=[]
        if title:out.append(('company_name',title[:300],'title'))
        if desc and desc.get('content'):out.append(('description',desc['content'][:2000],'meta description'))
        return out
    if adapter=='structured_company':
        # Contract fixture / permitted normalized public feeds; not a claim that a publisher exposes this schema.
        d=json.loads(raw);return [('company_name',r['name'][:300],f'companies[{i}].name') for i,r in enumerate(d['companies'][:500]) if isinstance(r.get('name'),str) and r['name'].strip()]
    raise ValueError('Unknown adapter')


def run_job(store,job,runtime,fetcher=fetch):
    """Policy/budget before fetch, recheck policy/lease before committing. No raw documents in logs."""
    try:
        with store.engine.begin() as c:
            p=dict(c.execute(select(source_policies).where(source_policies.c.id==job['policy_id'])).mappings().one());validate_policy(p,runtime);reserve_fetch(c,job,runtime.daily_limit)
        raw,meta=fetcher(p,runtime)
        observed=[] if raw is None else parse(raw,p['adapter'])
        with store.engine.begin() as c:
            fenced(c,job);q=select(source_policies).where(source_policies.c.id==p['id'])
            if c.dialect.name=='postgresql':q=q.with_for_update()
            current=dict(c.execute(q).mappings().one());allowed=validate_policy(current,runtime)
            if any(current[k]!=p[k] for k in ('url','version','adapter','allowed_fields','licence','purpose','approved_by','expires_at')):raise PermissionError('Policy changed')
            count=0
            if raw is not None:
                sha=hashlib.sha256(raw).hexdigest();snap=store.snapshot(c,p['source_id'],sha)
                def group(field,value,locator):
                    if p['adapter']=='company_page':return 'page'
                    if p['adapter']=='gleif':return locator.split('].')[0]+']'
                    return locator if p['adapter']=='structured_company' else key('observation',[field,value])
                permitted=[(f,v,l) for f,v,l in observed if f in allowed and v]
                names={group(f,v,l):v for f,v,l in permitted if f=='company_name'}
                legal_ids={group(f,v,l):v for f,v,l in permitted if f=='legal_id'}
                for field,value,locator in permitted:
                    g=group(field,value,locator);label=names.get(g)
                    # No RSS/resource title becomes a company. GLEIF uses the reported ID;
                    # normalized feeds use names, not unstable row position. No automatic legal merge.
                    kind='discovery_candidate' if label else 'source_observation'
                    stable=legal_ids.get(g) or (p['url'] if p['adapter']=='company_page' else label) or key('observation',[field,value])
                    subject=store.entity(c,kind,p['source_id']+':'+key('observation',stable),label or p['source_id'])
                    if store.blocked(c,subject):continue
                    store.claim(c,subject,field,value,snap,locator,status='observed');count+=1
            c.execute(update(source_policies).where(source_policies.c.id==p['id']).values(last_success=utcnow(),etag=meta.get('etag') or p.get('etag'),modified=meta.get('modified') or p.get('modified')))
            finish(c,job,'completed',result=json.dumps({'observations':count,'unchanged':raw is None}))
        return 'completed'
    except Exception as exc:
        state='blocked' if isinstance(exc,PermissionError) else 'queued' if isinstance(exc,(OSError,TimeoutError)) and job['attempts']<3 else 'failed'
        with store.engine.begin() as c:
            try:finish(c,job,state,error=type(exc).__name__)
            except PermissionError:return 'lease_lost'
        return state
