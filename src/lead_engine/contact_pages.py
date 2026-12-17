"""Explicit permitted first-party source acquisition and evidence proposals.

No inferred identity/contact is silently accepted. Source-scoped person IDs are
not merged across publishers. Existing source fetcher provides DNS/TLS pinning.
"""
from datetime import datetime,timezone,date
from urllib.parse import urlsplit
from pathlib import Path
import hashlib,json,os,re,subprocess
from bs4 import BeautifulSoup
from sqlalchemy import select
from .store import Store,entities,claims,key,legal_name
from .acquisition import RuntimePolicy,fetch,checked_url
from .professional import fresh
from .titles import linkedin_reference,match_title,CONCEPTS
from .email_patterns import business_email as named_email
from .contact_export import fixed_line,company_profile
from .discovery_scope import crawl,validate_fields as validate_scope,family,in_scope,document_locator,reviewed_websites
from .contact_documents import parse_visible,company_channels,contact_page_channels
from .domain_context import label as scope_label
from .public_document import kind as document_kind,blocks as document_blocks
from . import research_controls

def publication_date(raw):
    if raw.startswith(b'%PDF-'):return None
    soup=BeautifulSoup(raw,'html.parser')
    dates=set()
    for tag in soup.select('meta[property="article:published_time"],meta[itemprop="datePublished"],time[itemprop="datePublished"]')[:10]:
        val=tag.get('content') or tag.get('datetime')
        try:
            if isinstance(val,str):dates.add(date.fromisoformat(val[:10]).isoformat())
        except ValueError:continue
    return next(iter(dates)) if len(dates)==1 else None

def parse_people(raw,domain,company_name,target_ids,mode='equivalent',custom=(),aliases=()):
    """Bounded JSON-LD Person extraction, explicit employer only; candidates."""
    soup=BeautifulSoup(raw,'html.parser');out=[];seen=set()
    accepted_names={legal_name(x) for x in (company_name,*aliases)}
    def walk(v,depth=0):
        if depth>8:return
        if isinstance(v,list):
            for x in v[:100]:yield from walk(x,depth+1)
        elif isinstance(v,dict):
            if v.get('@type')=='Person' or isinstance(v.get('@type'),list) and 'Person' in v['@type']:yield v
            if '@graph' in v:yield from walk(v['@graph'],depth+1)
    for i,tag in enumerate(soup.select('script[type="application/ld+json"]')[:30]):
        try:doc=json.loads(tag.string or tag.get_text())
        except (ValueError,TypeError):continue
        for j,p in enumerate(walk(doc)):
            name,title=p.get('name'),p.get('jobTitle');emp=p.get('worksFor')
            if not isinstance(name,str) or not 3<=len(name)<=160 or not isinstance(title,str) or len(title)>160 or not isinstance(emp,dict) or not isinstance(emp.get('name'),str):continue
            if legal_name(emp['name']) not in accepted_names:continue
            if not match_title(title,target_ids,mode,custom):continue
            if re.search(r'[\r\n<>@]',name+title):continue
            sig=(name.casefold(),title.casefold())
            if sig in seen:continue
            seen.add(sig)
            raw_links=p.get('sameAs',[]);raw_links=[raw_links] if isinstance(raw_links,str) else raw_links
            links={u for s in raw_links[:20] if isinstance(s,str) and (u:=linkedin_reference(s))} if isinstance(raw_links,list) else set()
            email=p.get('email');email=named_email(email.removeprefix('mailto:'),domain) if isinstance(email,str) else None
            line=fixed_line(p.get('telephone'))
            out.append({'name':name,'title':title,'first_name':p.get('givenName') if isinstance(p.get('givenName'),str) else None,'last_name':p.get('familyName') if isinstance(p.get('familyName'),str) else None,'linkedin':next(iter(links)) if len(links)==1 else None,'email':email,'phone':line[0]+(' ext '+line[1] if line[1] else '') if line else None,'business_unit':scope_label(p.get('department')),'region':scope_label(p.get('workLocation',{}).get('address',{}).get('addressCountry')) if isinstance(p.get('workLocation'),dict) and isinstance(p['workLocation'].get('address'),dict) else None,'locator':f'JSON-LD[{i}].Person[{j}]'})
            if len(out)>=20:return out
    return out

def parse_company(raw,domain,company_name):
    soup=BeautifulSoup(raw,'html.parser');out=[];seen=set()
    for i,tag in enumerate(soup.select('script[type="application/ld+json"]')[:30]):
        try:doc=json.loads(tag.string or tag.get_text())
        except (ValueError,TypeError):continue
        queue=doc if isinstance(doc,list) else [doc]
        for j,o in enumerate(queue[:100]):
            if not isinstance(o,dict):continue
            children=o.get('@graph')
            if isinstance(children,list):queue.extend(children[:100])
        for j,o in enumerate(queue[:200]):
            if not isinstance(o,dict) or not isinstance(o.get('name'),str) or legal_name(o['name'])!=legal_name(company_name):continue
            typ=o.get('@type')
            if typ not in ('Organization','Corporation','LocalBusiness'):continue
            loc=f'JSON-LD[{i}].Organization[{j}]'
            tel=fixed_line(o.get('telephone'))
            email=o.get('email')
            if isinstance(email,str):email=email.removeprefix('mailto:').lower()
            else:email=''
            items=[]
            if tel:items.append(('business_channel',{'kind':'switchboard','value':tel[0],'owner':'company','published':True},loc))
            if re.fullmatch(r'(?:finance|accounts|operations|info|sales|reception|office|contact|enquiries)@'+re.escape(domain),email):
                items.append(('business_channel',{'kind':'general_email','value':email,'owner':'company','published':True},loc))
            links=o.get('sameAs',[]);links=[links] if isinstance(links,str) else links
            profiles={x for u in links[:20] if isinstance(u,str) and (x:=company_profile(u))} if isinstance(links,list) else set()
            if len(profiles)==1:items.append(('company_profile',next(iter(profiles)),loc))
            for pred,val,locator in items:
                k=json.dumps([pred,val],sort_keys=True)
                if k not in seen:out.append((pred,val,locator));seen.add(k)
    return out[:20]

def extract_domain_observations(raw,company_name,aliases=()):
    """An Organization's explicitly published generic inbox supplies a pending
    mail-domain proposal. A website, redirect or person address alone does not.
    """
    from .enrichment import normalize_email,FREE_DOMAINS
    from .mail_routing import valid_domain
    from .domain_migration import migration_observations
    if document_kind(raw)!='html':return migration_observations(document_blocks(raw),company_name,aliases)
    soup=BeautifulSoup(raw,'html.parser');out=[];names={legal_name(x) for x in (company_name,*aliases)}
    for i,tag in enumerate(soup.select('script[type="application/ld+json"]')[:30]):
        try:doc=json.loads(tag.string or tag.get_text())
        except (ValueError,TypeError):continue
        queue=doc if isinstance(doc,list) else [doc]
        flat=list(queue[:100])
        for obj in queue[:100]:
            if isinstance(obj,dict) and isinstance(obj.get('@graph'),list):flat.extend(obj['@graph'][:100])
        for j,o in enumerate(flat[:200]):
            if not isinstance(o,dict) or o.get('@type') not in ('Organization','Corporation','LocalBusiness') or not isinstance(o.get('name'),str) or legal_name(o['name']) not in names:continue
            # ContactPoint supplies explicit service geography; department
            # supplies a unit label, never a separate legal employer.
            groups=o.get('department',[]);groups=groups if isinstance(groups,list) else [groups]
            points=o.get('contactPoint',[]);points=points if isinstance(points,list) else [points]
            contexts=[(p,None) for p in points[:10] if isinstance(p,dict)]
            for dep in groups[:10]:
                if not isinstance(dep,dict) or not scope_label(dep.get('name')):continue
                if dep.get('legalName') or dep.get('identifier'):continue
                contexts.append((dep,scope_label(dep['name'])))
                children=dep.get('contactPoint',[]);children=children if isinstance(children,list) else [children]
                contexts.extend((p,scope_label(dep['name'])) for p in children[:5] if isinstance(p,dict))
            for k,(p,unit) in enumerate(contexts[:30]):
                val=p.get('email');email=normalize_email(val.removeprefix('mailto:')) if isinstance(val,str) else None
                if not email:continue
                local,dom=email.rsplit('@',1)
                if local not in {'finance','accounts','operations','info','sales','reception','office','contact','enquiries'} or dom in FREE_DOMAINS or not valid_domain(dom):continue
                region=scope_label(p.get('areaServed'))
                if not unit and not region:continue
                value={'domain':dom,'business_unit':unit,'region':region}
                for source_field,target_field in [('validFrom','valid_from'),('validThrough','valid_to')]:
                    if isinstance(p.get(source_field),str):value[target_field]=p[source_field][:10]
                from .domain_context import parse
                try:parse(value)
                except (ValueError,TypeError):continue
                out.append(('mail_domain',value,f'JSON-LD[{i}].Organization[{j}].contact scope[{k}]'))
            val=o.get('email')
            email=normalize_email(val.removeprefix('mailto:')) if isinstance(val,str) else None
            if not email:continue
            local,dom=email.rsplit('@',1)
            if local not in {'finance','accounts','operations','info','sales','reception','office','contact','enquiries'} or dom in FREE_DOMAINS or not valid_domain(dom):continue
            out.append(('mail_domain',dom,f'JSON-LD[{i}].Organization[{j}].email (generic company inbox)'))
    for t in soup(['script','style','noscript','template','iframe','svg']):t.decompose()
    for t in soup.select('[hidden],[aria-hidden="true"]'):t.decompose()
    generic={'finance','accounts','operations','info','sales','reception','office','contact','enquiries'}
    for i,tag in enumerate(soup.select('address,.contact-details,.company-contact')[:40]):
        block=tag.get_text(' ',strip=True)
        if len(block)>1800 or not any(re.search(r'(?<!\w)'+re.escape(n)+r'(?!\w)',legal_name(block)) for n in names):continue
        # Plain-text contact boxes must explicitly pair a single employer with
        # a labelled inbox. Do not assign a designer's or agent's address.
        if not tag.select_one('a[href^="mailto:"]') and block.count('@')==1:
            match=re.fullmatch(r'(.{2,160}?)[\s,|:–-]+(?:e-?mail|enquiries|contact)\s*:?\s*'
                               r'([a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]{2,})[.]?',block,re.I)
            if match and legal_name(match[1]) in names:
                email=normalize_email(match[2])
                if email:
                    local,dom=email.rsplit('@',1)
                    if local in generic and dom not in FREE_DOMAINS and valid_domain(dom):
                        out.append(('mail_domain',dom,f'HTML company contact block {i+1}, labelled inbox'))
        for a in tag.select('a[href]')[:20]:
            href=a.get('href','')
            if not isinstance(href,str) or not href.startswith('mailto:'):continue
            email=normalize_email(href[7:].split('?')[0])
            if not email:continue
            local,dom=email.rsplit('@',1)
            if local in generic and dom not in FREE_DOMAINS and valid_domain(dom):
                out.append(('mail_domain',dom,f'HTML company contact block {i+1}, generic inbox'))
    text_blocks=[(f'HTML migration paragraph {i+1}',p.get_text(' ',strip=True)) for i,p in enumerate(soup.select('p,li')[:800])]
    out.extend(migration_observations(text_blocks,company_name,aliases))
    return list({(p,json.dumps(v,sort_keys=True),loc):(p,v,loc) for p,v,loc in out}.values())[:10]

def collect(store,job,*,fetcher=fetch,capture=None):
    """Research one approved publisher scope; persist exact document provenance."""
    from .contact_queue import manifest_for,reserve_host
    from .production_store import reserve_fetch,fenced,finish
    from sqlalchemy import text
    with store.engine.begin() as c:
        fenced(c,job);manifest=manifest_for(c,job,lock_policy=True)
    required={'company_id','source_id','url','approved_by','licence','purpose','expires_at','allowed_fields','domain','title_ids','match_mode','custom_titles','scope','person_id','target_fields','department','seniority'}
    if set(manifest)!=required:raise ValueError('Invalid source manifest')
    if manifest['purpose']!='professional business contact research' or not manifest['approved_by'] or not manifest['licence']:raise PermissionError('Missing source permission')
    exp=datetime.fromisoformat(manifest['expires_at'])
    if exp.tzinfo is None or exp<=datetime.now(timezone.utc):raise PermissionError('Expired approval')
    allowed=set(manifest['allowed_fields'])
    if allowed&{'role','profile','email','phone','company_channel','company_profile'}:
        allowed=allowed&set(manifest.get('target_fields',('role','profile','email','phone','company_channel','company_profile')))|({'pattern_examples'} if 'pattern_examples' in allowed and not manifest.get('person_id') and 'email' in manifest.get('target_fields',('email',)) else set())
    if not allowed or not allowed<={'role','profile','email','phone','company_channel','company_profile','pattern_examples','mail_domain_discovery','company_identity_discovery'}:raise PermissionError('Invalid field approval')
    domain=manifest['domain'].lower();seed=manifest['url']
    with store.engine.connect() as c:websites=reviewed_websites(c,manifest['company_id'])
    scope=validate_scope(seed,manifest['scope'],domain,websites,allowed)
    origin=family(seed);company_id=manifest['company_id']
    first_party=allowed!={'company_identity_discovery'} and (scope is None or scope['publisher_kind']=='first_party')
    def check(c):
        if store.blocked(c,company_id) or exp<=datetime.now(timezone.utc):raise PermissionError('Suppressed or expired')
        company=c.execute(select(entities).where(entities.c.id==company_id,entities.c.kind=='legal_entity')).mappings().one()
        current_sites=reviewed_websites(c,company_id)
        if validate_scope(seed,manifest['scope'],domain,current_sites,allowed)!=scope:raise PermissionError('Website association changed')
        if allowed=={'mail_domain_discovery'}:
            if domain not in current_sites or not first_party:raise PermissionError('Reviewed website ownership required')
        elif allowed!={'company_identity_discovery'}:
            from .email_intelligence import domains as current_domains
            if domain not in current_domains(store,c,company_id):raise PermissionError('Reviewed official mail domain required')
        from .company_identity import reviewed_aliases
        return company['label'],company['native_id'],tuple(reviewed_aliases(c,company_id)) if research_controls.active('entity_reconciliation') else ()
    with store.engine.begin() as c:
        fenced(c,job)
        company_name,native_id,aliases=check(c)
    redirects=[]
    def get(url):
        # /robots.txt is the sole non-content control document, on the same host.
        robots='https://'+checked_url(seed).hostname+'/robots.txt'
        if not in_scope(seed,scope,url) and not (scope is not None and url==robots):raise PermissionError('URL outside approval')
        with store.engine.begin() as c:
            fenced(c,job)
            if manifest_for(c,job,lock_policy=True)!=manifest:raise PermissionError('Source changed')
            if check(c)!=(company_name,native_id,aliases):raise PermissionError('Corporate identity changed')
            reserve_fetch(c,job,200,resource=url);reserve_host(c,origin)
        policy={'enabled':True,'expires_at':exp,'adapter':'company_page','approved_by':manifest['approved_by'],'licence':manifest['licence'],'purpose':manifest['purpose'],'allowed_fields':'["company_name"]','interval_seconds':3600,'url':url}
        if allowed=={'company_identity_discovery'} and url!=robots:policy['record_redirect']=True
        raw,meta=fetcher(policy,RuntimePolicy(live=True))
        if allowed=={'company_identity_discovery'} and meta.get('redirect_target'):
            redirects.append((url,{'status':meta['redirect_status'],'target_url':meta['redirect_target']}))
        return raw,meta
    mode='live' if fetcher is fetch else 'contract_fixture'
    use_index=(os.getenv('KW_ROLE_INDEX')=='1' and first_party and 'role' in allowed
               and scope is not None and not manifest['person_id'])
    preferred=[]
    if use_index:
        from .role_index import remembered
        with store.engine.connect() as c:
            preferred=remembered(c,job,company_id,mode,manifest['title_ids'])
    docs,failures=crawl(seed,scope,get,preferred=preferred)
    from .document_evidence import record,prune
    count=0;receipts=[];seen_hashes=set();duplicates=0;published_emails=0;company_count=0
    shadow_enabled=(os.getenv('KW_CONTACT_SHADOW')=='1' and first_party and
                    {'role','profile','email','phone'}<=allowed and not manifest['person_id']
                    and not manifest['department'] and not manifest['seniority'])
    shadow_pages=[]
    research_pages=[]
    shadow_people=[]
    for url,raw in docs:
        sha=hashlib.sha256(raw).hexdigest()
        if sha in seen_hashes:
            duplicates+=1;continue
        seen_hashes.add(sha)
        try:
            title_ids=list(CONCEPTS) if 'pattern_examples' in allowed and {'role','email'}<=allowed else manifest['title_ids']
            args=(domain,company_name,title_ids,manifest['match_mode'],manifest['custom_titles'])
            published=publication_date(raw) if research_controls.active('document_mining') and document_kind(raw)=='html' else None
            # W1/A6: page freshness (published > dated news > copyright year).
            from .freshness import page_freshness
            page_fresh=page_freshness(raw) if document_kind(raw)=='html' else {'date':None,'basis':'undated'}
            # W1/A7: detect (never decode) publisher email obfuscation.
            from .contact_status import obfuscated_email
            obfuscated=bool(first_party and document_kind(raw)=='html' and obfuscated_email(raw))
            obs=[]
            if 'role' in allowed:
                if document_kind(raw)=='html':obs=parse_people(raw,*args,aliases=aliases)
                if first_party and document_kind(raw)=='html' and os.getenv('KW_LINKED_BIOS')=='1':
                    from .contact_documents import linked_biographies
                    obs.extend(linked_biographies(raw,domain,title_ids,manifest['match_mode'],manifest['custom_titles'],
                                                   employers=(company_name,*aliases)))
                visible=parse_visible(raw,*args,first_party=first_party,aliases=aliases) if research_controls.active('document_mining') else []
                seen={(x['name'].casefold(),x['title'].casefold(),x['linkedin'],x['email'],x['phone']) for x in obs}
                obs.extend(x for x in visible if (x['name'].casefold(),x['title'].casefold(),x['linkedin'],x['email'],x['phone']) not in seen)
            if obs and any(o.get('phone') for o in obs) and document_kind(raw)=='html':
                from .office_lines import suppress_shared
                suppress_shared(obs, BeautifulSoup(raw,'html.parser').get_text(' ',strip=True))
            company_obs=[]
            if allowed=={'mail_domain_discovery'}:company_obs=extract_domain_observations(raw,company_name,aliases)
            if allowed=={'company_identity_discovery'} and document_kind(raw)=='html':
                from .company_identity import identity_observations
                registration=native_id[4:] if native_id and native_id.startswith('CRO:') else None
                company_obs=identity_observations(raw,company_name,registration)
            if allowed&{'company_channel','company_profile'} and document_kind(raw)=='html':
                company_obs=parse_company(raw,domain,company_name)+company_channels(raw,domain,company_name,first_party)
                if 'company_channel' in allowed:
                    for channel in contact_page_channels(raw,url,domain,first_party):
                        if not any(old[:2]==channel[:2] for old in company_obs):
                            company_obs.append(channel)
        except (ValueError,TypeError,TimeoutError):
            failures+=1;continue
        except subprocess.TimeoutExpired:
            failures+=1;continue
        sha=hashlib.sha256(raw).hexdigest()
        with store.engine.begin() as c:
            if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
            fenced(c,job)
            if manifest_for(c,job,lock_policy=True)!=manifest or not in_scope(seed,scope,url):raise PermissionError('Source changed')
            if check(c)!=(company_name,native_id,aliases):raise PermissionError('Corporate identity changed')
            sid=manifest['source_id']
            from .store import sources
            source=c.execute(select(sources).where(sources.c.id==sid)).mappings().one()
            if source['url']!=seed or source['origin_family']!=origin or not source['approved_local']:raise PermissionError('Source binding mismatch')
            snap=store.snapshot(c,sid,sha,len(obs)+len(company_obs))
            category='identity_only' if allowed=={'company_identity_discovery'} else 'first_party' if first_party else 'third_party'
            method='pdf_ocr' if raw.startswith(b'%PDF-') and any('(OCR' in x['locator'] for x in obs) else 'pdf_text' if raw.startswith(b'%PDF-') else 'html_jsonld_visible' if document_kind(raw)=='html' else document_kind(raw)
            if obfuscated and 'email' in allowed:
                from .document_evidence import PROTECTED_HTML
                method=PROTECTED_HTML
            doc_id=record(c,job,company_id,snap,url,sha,category,published,method,mode,len(obs)+len(company_obs),
                          raw_html=raw if use_index and document_kind(raw)=="html" else None)
            receipts.append({'url':url,'sha256':sha,'snapshot_id':snap,'document_evidence_id':doc_id,'method':method,'observations':len(obs)+len(company_obs)})
            for pred,val,loc in company_obs:
                if (pred=='business_channel' and 'company_channel' in allowed) or (pred=='company_profile' and 'company_profile' in allowed) or (pred=='mail_domain' and allowed=={'mail_domain_discovery'}) or (pred=='company_identity_observation' and allowed=={'company_identity_discovery'}):
                    store.claim(c,company_id,pred,val,snap,document_locator(url,loc),status='pending');company_count+=1
            compare_page=(shadow_enabled and len(shadow_pages)<8 and not obfuscated
                          and len(raw)<=2_000_000 and document_kind(raw)=='html'
                          and urlsplit(url).hostname.removeprefix('www.')==domain)
            if (capture is not None and first_party and not obfuscated and not published
                    and {'role','profile','email','phone'} <= allowed and len(research_pages)<8
                    and len(raw)<=2_000_000 and document_kind(raw)=='html'
                    and urlsplit(url).hostname.removeprefix('www.')==domain):
                research_pages.append((url,raw))
            if compare_page:
                shadow_pages.append((url,raw))
            for item in obs[:40]:
                native=sid+':'+key('candidate',[company_id,item['name'].casefold(),item['title'].casefold()])
                # Check the deterministic ID before attempting an INSERT (RLS
                # intentionally hides suppressed identities).
                if manifest.get('person_id') and key('person',native)!=manifest['person_id']:continue
                if store.blocked(c,key('person',native),company_id):continue
                if compare_page:
                    shadow_people.append((item['name'],item['title']))
                pid=store.entity(c,'person',native,item['name'])
                role={'title':item['title']}
                if published:role['published_on']=published
                if page_fresh['date']:role['evidence_date']=page_fresh['date'];role['evidence_date_basis']=page_fresh['basis']
                role['source_category']=category
                for k in ('first_name','last_name','business_unit','region'):
                    if item.get(k):role[k]=item[k]
                loc=document_locator(url,item['locator'])
                store.claim(c,pid,'works_at',role,snap,loc,object_id=company_id,status='pending')
                if 'profile' in allowed and item['linkedin']:store.claim(c,pid,'professional_profile',{'url':item['linkedin'],'identity_reviewed':False},snap,loc,object_id=company_id,status='pending')
                if 'email' in allowed and item['email']:
                    published_emails+=1
                    store.claim(c,pid,'professional_email_candidate',{'email':item['email'],'origin':'published','association_reviewed':False,**({'published_on':published} if published else {})},snap,loc,object_id=company_id,status='pending')
                if 'phone' in allowed and item['phone']:store.claim(c,pid,'professional_phone',{'value':item['phone'],'owner':'person','published':True,'association_reviewed':False},snap,loc,object_id=company_id,status='pending')
                count+=1
    for url,value in redirects:
        with store.engine.begin() as c:
            if c.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
            fenced(c,job)
            if manifest_for(c,job,lock_policy=True)!=manifest or not in_scope(seed,scope,url):raise PermissionError('Source changed')
            if check(c)!=(company_name,native_id,aliases):raise PermissionError('Corporate identity changed')
            raw_receipt=json.dumps({'kind':'http_redirect_metadata','url':url,**value},sort_keys=True).encode()
            sha=hashlib.sha256(raw_receipt).hexdigest()
            snap=store.snapshot(c,manifest['source_id'],sha,1)
            doc_id=record(c,job,company_id,snap,url,sha,'identity_only',None,'http_redirect_metadata',mode,1)
            store.claim(c,company_id,'company_redirect_candidate',value,snap,document_locator(url,'HTTP Location response header; not followed'),status='pending')
            receipts.append({'url':url,'sha256':sha,'snapshot_id':snap,'document_evidence_id':doc_id,'method':'http_redirect_metadata','observations':1})
            company_count+=1
    # Result metadata is deliberately free of names/contact channels.
    result={'candidates':count,'documents':len(receipts),'retrieved':len(docs)+len(redirects),'duplicates':duplicates,'published_emails':published_emails,'company_observations':company_count,'document_failures':failures,'mode':mode,'document_receipts':receipts}
    if shadow_pages:
        from .contact_shadow import measure
        try:
            with store.engine.connect() as c:
                def blocked(name, title):
                    native=manifest['source_id']+':'+key('candidate',[company_id,name.casefold(),title.casefold()])
                    return store.blocked(c,key('person',native),company_id)
                diagnostic=measure(manifest,allowed,first_party,company_name,shadow_pages,shadow_people,blocked)
            if diagnostic is not None:
                result['contact_shadow']=diagnostic
        except Exception:
            # A diagnostic parser failure must not invalidate approved observations.
            result['contact_shadow']={'failures':1}
    with store.engine.begin() as c:
        if manifest_for(c,job,lock_policy=True)!=manifest:raise PermissionError('Source changed')
        prune(c)
        finish(c,job,'completed',result=json.dumps(result))
    if research_pages:
        capture.add(company_id,domain,job['policy_id'],research_pages)
    return result
