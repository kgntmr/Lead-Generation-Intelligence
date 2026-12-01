"""Explicit permitted first-party source acquisition and evidence proposals.

No inferred identity/contact is silently accepted. Source-scoped person IDs are
not merged across publishers. Existing source fetcher provides DNS/TLS pinning.
"""
from datetime import datetime,timezone
from urllib.parse import urlsplit
from pathlib import Path
import hashlib,json,re
from bs4 import BeautifulSoup
from sqlalchemy import select
from .store import Store,entities,claims,key,legal_name
from .acquisition import RuntimePolicy,fetch,checked_url
from .professional import fresh
from .titles import linkedin_reference,match_title
from .enrichment import named_email
from .contact_export import fixed_line,company_profile

def parse_people(raw,domain,company_name,target_ids,mode='equivalent',custom=()):
    """Bounded JSON-LD Person extraction, explicit employer only; candidates."""
    soup=BeautifulSoup(raw,'html.parser');out=[];seen=set()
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
            if legal_name(emp['name'])!=legal_name(company_name):continue
            if not match_title(title,target_ids,mode,custom):continue
            if re.search(r'[\r\n<>@]',name+title):continue
            sig=(name.casefold(),title.casefold())
            if sig in seen:continue
            seen.add(sig)
            raw_links=p.get('sameAs',[]);raw_links=[raw_links] if isinstance(raw_links,str) else raw_links
            links={u for s in raw_links[:20] if isinstance(s,str) and (u:=linkedin_reference(s))} if isinstance(raw_links,list) else set()
            email=p.get('email');email=named_email(email.removeprefix('mailto:'),domain) if isinstance(email,str) else None
            line=fixed_line(p.get('telephone'))
            out.append({'name':name,'title':title,'first_name':p.get('givenName') if isinstance(p.get('givenName'),str) else None,'last_name':p.get('familyName') if isinstance(p.get('familyName'),str) else None,'linkedin':next(iter(links)) if len(links)==1 else None,'email':email,'phone':line[0]+(' ext '+line[1] if line[1] else '') if line else None,'locator':f'JSON-LD[{i}].Person[{j}]'})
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

def collect(store,job,*,fetcher=fetch):
    """Operator-approved exact first-party URL, single finite call; no idle worker."""
    from .contact_queue import manifest_for,reserve_host
    from .production_store import reserve_fetch,fenced,finish
    with store.engine.begin() as c:
        fenced(c,job);manifest=manifest_for(c,job,lock_policy=True)
        reserve_fetch(c,job,200);reserve_host(c,manifest['domain'])
    required={'company_id','source_id','url','approved_by','licence','purpose','expires_at','allowed_fields','domain','title_ids','match_mode','custom_titles'}
    if set(manifest)!=required:raise ValueError('Invalid source manifest')
    if manifest['purpose']!='professional business contact research' or not manifest['approved_by'] or not manifest['licence']:raise PermissionError('Missing source permission')
    exp=datetime.fromisoformat(manifest['expires_at'])
    if exp.tzinfo is None or exp<=datetime.now(timezone.utc):raise PermissionError('Expired approval')
    allowed=set(manifest['allowed_fields'])
    if not allowed or not allowed<={'role','profile','email','phone','company_channel','company_profile'}:raise PermissionError('Invalid field approval')
    u=checked_url(manifest['url']);domain=manifest['domain'].lower()
    if u.hostname not in {domain,'www.'+domain} or domain.endswith('linkedin.com'):raise PermissionError('First-party domain only')
    company_id=manifest['company_id']
    def check(c):
        if store.blocked(c,company_id) or exp<=datetime.now(timezone.utc):raise PermissionError('Suppressed or expired')
        company=c.execute(select(entities).where(entities.c.id==company_id,entities.c.kind=='legal_entity')).mappings().one()
        domains=c.execute(select(claims).where(claims.c.subject_id==company_id,claims.c.predicate=='mail_domain')).mappings()
        if not any(fresh(r) and json.loads(r['value_json'])==domain for r in domains):raise PermissionError('Reviewed official domain required')
        return company['label']
    with store.engine.begin() as c:
        fenced(c,job)
        if manifest_for(c,job)!=manifest:raise PermissionError('Source changed')
        company_name=check(c)
    # The existing transport only permits exact URLs and bounded content.
    policy={'enabled':True,'expires_at':exp,'adapter':'company_page','approved_by':manifest['approved_by'],'licence':manifest['licence'],'purpose':manifest['purpose'],'allowed_fields':'["company_name"]','interval_seconds':3600,'url':manifest['url']}
    raw,_=fetcher(policy,RuntimePolicy(live=True))
    mode='live' if fetcher is fetch else 'contract_fixture'
    if raw is None:
        with store.engine.begin() as c:
            if manifest_for(c,job,lock_policy=True)!=manifest:raise PermissionError('Source changed')
            finish(c,job,'completed',result=json.dumps({'candidates':0,'receipt':'unchanged','mode':mode}))
        return {'candidates':0,'receipt':'unchanged','mode':mode}
    observations=parse_people(raw,domain,company_name,manifest['title_ids'],manifest['match_mode'],manifest['custom_titles']) if 'role' in allowed else []
    company_observations=parse_company(raw,domain,company_name) if allowed&{'company_channel','company_profile'} else []
    sha=hashlib.sha256(raw).hexdigest()
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':
            from sqlalchemy import text
            c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
        fenced(c,job)
        if manifest_for(c,job,lock_policy=True)!=manifest:raise PermissionError('Source changed')
        check(c)
        sid=manifest['source_id']
        from .store import sources
        source=c.execute(select(sources).where(sources.c.id==sid)).mappings().one()
        if source['url']!=manifest['url'] or source['origin_family']!=domain or not source['approved_local']:raise PermissionError('Source binding mismatch')
        snap=store.snapshot(c,sid,sha,len(observations))
        count=0
        for pred,val,loc in company_observations:
            if (pred=='business_channel' and 'company_channel' in allowed) or (pred=='company_profile' and 'company_profile' in allowed):
                store.claim(c,company_id,pred,val,snap,loc,status='pending')
        for item in observations:
            pid=store.entity(c,'person',sid+':'+key('candidate',[company_id,item['name'].casefold(),item['title'].casefold()]),item['name'])
            if store.blocked(c,pid,company_id):continue
            role={'title':item['title']}
            for k in ('first_name','last_name'):
                if item[k]:role[k]=item[k]
            store.claim(c,pid,'works_at',role,snap,item['locator'],object_id=company_id,status='pending')
            if 'profile' in allowed and item['linkedin']:store.claim(c,pid,'professional_profile',{'url':item['linkedin'],'identity_reviewed':False},snap,item['locator'],object_id=company_id,status='pending')
            if 'email' in allowed and item['email']:store.claim(c,pid,'professional_email_candidate',{'email':item['email'],'origin':'published','association_reviewed':False},snap,item['locator'],object_id=company_id,status='pending')
            if 'phone' in allowed and item['phone']:store.claim(c,pid,'professional_phone',{'value':item['phone'],'owner':'person','published':True,'association_reviewed':False},snap,item['locator'],object_id=company_id,status='pending')
            count+=1
        finish(c,job,'completed',result=json.dumps({'candidates':count,'receipt':sha,'snapshot_id':snap,'mode':mode}))
    return {'candidates':count,'receipt':sha,'snapshot_id':snap,'mode':mode}

