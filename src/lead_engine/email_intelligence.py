"""Private, read-time evidence reconciliation plus durable derived pattern receipts.

Canonical observed facts remain in claims. Derived pattern receipts contain
only rule statistics and supporting claim IDs, never inferred addresses.
Hypotheses are recomputed from still-permitted, current evidence on each read.
"""
from collections import defaultdict,Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta,date
from urllib.parse import urlsplit
import json,os,time
from sqlalchemy import Table,Column,String,Text,Integer,DateTime,ForeignKey,select,delete,text
from .store import m,claims,entities,sources,snapshots,key,digest
from .production_store import utcnow,aware,insert_once
from .professional import fresh,reviewed_people
from .contact_policy import claim_allowed
from .discovery_scope import split_locator
from .email_patterns import business_email,learn,generate,person_token
from .enrichment import FREE_DOMAINS
from . import mail_routing

pattern_receipts=Table('company_email_pattern_receipts',m,
    Column('id',String(80),primary_key=True),Column('company_id',ForeignKey('entities.id'),nullable=False,index=True),
    Column('domain',String(253),nullable=False),Column('pattern',String(80),nullable=False),
    Column('evidence_json',Text,nullable=False),Column('computed_at',DateTime(timezone=True),nullable=False),
    Column('expires_at',DateTime(timezone=True),nullable=False))
research_receipts=Table('email_enrichment_receipts',m,
    Column('id',String(80),primary_key=True),Column('request_id',ForeignKey('lead_requests.id'),nullable=False,index=True),
    Column('company_id',ForeignKey('entities.id'),nullable=False),
    Column('summary_json',Text,nullable=False),Column('computed_at',DateTime(timezone=True),nullable=False),
    Column('expires_at',DateTime(timezone=True),nullable=False))
NEW_TABLES=(pattern_receipts,research_receipts,mail_routing.cache)
WEIGHTS={'direct':18,'identity':10,'domain':8,'pattern':12,'corroboration':8,'recency':6,'routing':4,'mailbox':8,'contradiction':18}
TIER={'OBSERVED_OFFICIAL':1,'OBSERVED_CORROBORATED':2,'OBSERVED_THIRD_PARTY':3,'INFERRED_STRONG_PATTERN':4,'INFERRED_WEAK_PATTERN':5}
def enabled():return os.environ.get('KW_EMAIL_INTELLIGENCE_ENABLED','1')=='1'
def scoring_weights():
    raw=os.environ.get('KW_EMAIL_RANK_WEIGHTS')
    if not raw:return WEIGHTS.copy()
    vals=json.loads(raw)
    if not isinstance(vals,dict) or set(vals)!=set(WEIGHTS) or any(type(v) is not int or not 0<=v<=25 for v in vals.values()):raise ValueError('Invalid ranking weights')
    return vals
def usable(c,r,days=60):
    if not fresh(r,days) or not claim_allowed(c,r):return False
    try:
        v=json.loads(r['value_json'])
        if isinstance(v,dict) and v.get('published_on'):
            age=(date.today()-date.fromisoformat(v['published_on'])).days
            if age<0 or age>365:return False
    except (ValueError,TypeError):return False
    return True
def evidence(c,r):
    s=c.execute(select(sources.c.url,sources.c.publisher,snapshots.c.sha256).join(snapshots,sources.c.id==snapshots.c.source_id).where(snapshots.c.id==r['snapshot_id'])).mappings().one()
    url,loc=split_locator(r['locator'])
    v=json.loads(r['value_json'])
    from .document_evidence import provenance
    return {'claim_id':r['id'],'url':url or s['url'],'locator':loc,'publisher':s['publisher'],'origin_family':r['origin_family'],'research_provenance':provenance(c,r),
            'snapshot_hash':s['sha256'],'observed_at':r['observed_at'],'published_on':v.get('published_on') if isinstance(v,dict) else None,
            'origin_status':r['origin_status'],'evidence_status':r['status'],'independence_key':r['origin_family']+':'+s['sha256']}
def domains(store,c,company_id):
    from .domain_context import observations,eligible
    return eligible(observations(store,c,company_id))
def company_roles(store,c,company_id):
    q=select(claims,entities.c.label).join(entities,entities.c.id==claims.c.subject_id).where(claims.c.object_id==company_id,claims.c.predicate=='works_at',claims.c.status=='accepted',entities.c.kind=='person').order_by(claims.c.id).limit(2001)
    rows=list(c.execute(q).mappings())
    if len(rows)>2000:raise ValueError('Company role evidence budget exhausted')
    grouped=defaultdict(list)
    for r in rows:
        if usable(c,r) and not store.blocked(c,r['subject_id'],company_id):grouped[r['subject_id']].append(r)
    roles={};conflicts=set()
    for pid,rs in grouped.items():
        vals=[json.loads(r['value_json']) for r in rs]
        if not all(isinstance(v,dict) and isinstance(v.get('title'),str) for v in vals):
            conflicts.add(pid);continue
        if len({v['title'].casefold().strip() for v in vals})!=1:conflicts.add(pid);continue
        parts={(v['first_name'],v['last_name']) for v in vals if isinstance(v.get('first_name'),str) and isinstance(v.get('last_name'),str)}
        if len(parts)>1:conflicts.add(pid);continue
        first,last=next(iter(parts)) if parts else ('','')
        if first and last and person_token(first+' '+last)!=person_token(rs[0]['label']):conflicts.add(pid);continue
        chosen=next((r for r in rs if json.loads(r['value_json']).get('first_name')==first and json.loads(r['value_json']).get('last_name')==last),rs[0])
        from .domain_context import scope
        scopes={tuple(scope(v).items()) for v in vals if any(scope(v).values())}
        if len(scopes)>1:conflicts.add(pid);continue
        role_scope=dict(next(iter(scopes))) if scopes else scope({})
        roles[pid]={**role_scope,'name':rs[0]['label'],'title':vals[0]['title'],'first':first,'last':last,'role_id':chosen['id'],'evidence':evidence(c,chosen)}
    from .identity_reconciliation import groups
    from . import research_controls
    metadata,identity_conflicts=groups(store,c,company_id,roles)
    if not research_controls.active('entity_reconciliation'):
        for pid,m in metadata.items():
            if len(m['equivalent_person_ids'])>1:identity_conflicts.add(pid)
        metadata={pid:{'canonical_person_id':pid,'equivalent_person_ids':[pid],'identity_evidence_ids':[],'identity_confidence':'source_scoped_without_reconciliation'} for pid in roles}
    conflicts.update(identity_conflicts)
    for pid in roles:
        roles[pid].update(metadata[pid])
        if len({(roles[p]['business_unit'],roles[p]['region']) for p in metadata[pid]['equivalent_person_ids']})>1:conflicts.update(metadata[pid]['equivalent_person_ids'])
    return roles,conflicts
def observed(store,c,company,roles,conflicts,known_domains):
    q=select(claims).where(claims.c.object_id==company,claims.c.predicate=='professional_email_candidate',claims.c.status=='accepted').order_by(claims.c.id).limit(4001)
    rows=list(c.execute(q).mappings())
    if len(rows)>4000:raise ValueError('Company email evidence budget exhausted')
    from .domain_context import observations as domain_observations,eligible
    domain_records=domain_observations(store,c,company)
    out=defaultdict(list)
    for r in rows:
        pid=r['subject_id']
        if pid not in roles or pid in conflicts or not usable(c,r) or store.blocked(c,pid,company):continue
        v=json.loads(r['value_json'])
        if not isinstance(v,dict) or v.get('association_reviewed') is not True or v.get('origin') not in {'published','approved_provider'}:continue
        address=v.get('email','')
        if not isinstance(address,str) or '@' not in address:continue
        domain=mail_routing.valid_domain(address.rsplit('@',1)[1])
        if domain not in known_domains or domain not in eligible(domain_records,roles[pid]):continue
        address=business_email(address,domain)
        if not address:continue
        ev=evidence(c,r)
        role=roles[pid]
        canonical=role['canonical_person_id']
        out[canonical].append({'person_id':canonical,'source_person_id':pid,'email':address,'domain':domain,'first':role['first'],'last':role['last'],
                         'role_id':role['role_id'],'origin':v['origin'],'business_unit':role['business_unit'],'region':role['region'],**ev})
    return out
def reverse_conflict(store,c,address,pid,company,*,equivalent_ids=()):
    # Local reverse lookup only. No inferred address is sent to a search or
    # verification service. Historical associations are not current conflicts.
    q=select(claims).where(claims.c.predicate=='professional_email_candidate',claims.c.status=='accepted',claims.c.value_json.contains(address,autoescape=True)).limit(201)
    rows=list(c.execute(q).mappings())
    if len(rows)>200:return True
    for r in rows:
        if r['subject_id'] in ({pid}|set(equivalent_ids)) and r['object_id']==company:continue
        if not usable(c,r) or store.blocked(c,r['subject_id'],r['object_id']):continue
        v=json.loads(r['value_json'])
        if not isinstance(v,dict) or v.get('email','').lower()!=address or v.get('association_reviewed') is not True:continue
        links=c.execute(select(claims).where(claims.c.subject_id==r['subject_id'],claims.c.object_id==r['object_id'],claims.c.predicate=='works_at',claims.c.status=='accepted')).mappings()
        if any(usable(c,x) for x in links):return True
    return False
def source_tier(records,domain,website_domains=()):
    # Official means the actual publisher host matches a reviewed employer
    # mail domain. A separate website domain is not assumed to be official.
    hosts={urlsplit(r['url']).hostname for r in records if r['origin']=='published'}
    if hosts&({domain,'www.'+domain}|{host for d in website_domains for host in (d,'www.'+d)}):return 'OBSERVED_OFFICIAL'
    families=set();hashes=set()
    for r in sorted(records,key=lambda x:(x['origin_family'],x['snapshot_hash'])):
        if r['snapshot_hash'] not in hashes:families.add(r['origin_family']);hashes.add(r['snapshot_hash'])
    return 'OBSERVED_CORROBORATED' if len(families)>=2 else 'OBSERVED_THIRD_PARTY'
def candidate_limit():
    limit=int(os.environ.get('KW_EMAIL_CANDIDATE_LIMIT','3'))
    if not 1<=limit<=3:raise ValueError('Candidate limit must be 1–3')
    return limit

def recency(records):
    """Ordinal freshness from actual evidence dates, not a constant bonus."""
    scores=[]
    for record in records:
        try:
            age=(utcnow()-datetime.fromisoformat(record['observed_at'])).total_seconds()/86400
            if record.get('published_on'):
                age=max(age,(date.today()-date.fromisoformat(record['published_on'])).days)
            scores.append(max(0,1-max(0,age)/365))
        except (ValueError,TypeError,KeyError):continue
    return max(scores,default=0)

def ranking(candidate,weights):
    observed=candidate['classification'].startswith('OBSERVED_')
    parts={'direct':int(observed),'identity':1,'domain':1,'pattern':1 if candidate.get('pattern_confidence')=='strong' else .5 if candidate.get('pattern_confidence')=='weak' else 0,
        'corroboration':min(1,len(candidate.get('origin_families',[]))/2),'recency':candidate.get('recency',0),
        'routing':1 if candidate['domain_validation']['status']=='MAIL_ROUTING_PRESENT' else 0,
        'mailbox':1 if candidate.get('mailbox_verification')=='deliverable' else 0,'contradiction':-int(bool(candidate.get('conflicts')))}
    breakdown={k:round(weights[k]*v,3) for k,v in parts.items()}
    candidate['ranking_score']=round(sum(breakdown.values()),3);candidate['ranking_explanation']=breakdown
    candidate['evidence_strength']=candidate['classification'];candidate['identity_confidence']='reviewed_current_role'
    candidate['domain_confidence']='reviewed_exact_employer'
    return candidate
def project(store,c,company_id,body,*,include_mailbox=False,methods=None,target_person_id=None):
    """Read-only projection from current reviewed claims, no network or writes.

    A derived receipt never authorizes reuse; all contributing claims are
    rechecked. Candidate addresses are confined to this private research view.
    """
    from .research_controls import projection_methods
    methods=set(methods) if methods is not None else projection_methods()
    if store.blocked(c,company_id):return {'company_id':company_id,'status':'suppressed','people':[],'patterns':[],'domains':[]}
    company=c.execute(select(entities.c.label).where(entities.c.id==company_id)).scalar_one_or_none()
    if not company:return {'company_id':company_id,'status':'unavailable','people':[],'patterns':[],'domains':[]}
    from .discovery_scope import reviewed_websites
    websites=reviewed_websites(c,company_id)
    from .domain_context import observations,eligible,patterns as scoped_patterns
    domain_records=observations(store,c,company_id)
    known=eligible(domain_records)
    limit=candidate_limit()
    validations={d:(mail_routing.cached(c,d) if 'dns_cache' in methods else None) or {'status':'NOT_CHECKED','mode':'disabled_or_not_cached','mailbox_verification':'NOT_CHECKED'} for d in known}
    roles,conflicts=company_roles(store,c,company_id)
    obs=observed(store,c,company_id,roles,conflicts,known)
    obs={pid:[r for r in rs if r['domain'] in eligible(domain_records,roles[pid])] for pid,rs in obs.items()}
    examples=[r for pid,rs in obs.items() for r in rs if r['origin']=='published' and r['first'] and r['last']]
    if 'reverse' in methods:
        bad={(r['person_id'],r['email']) for r in examples if reverse_conflict(store,c,r['email'],r['person_id'],company_id,equivalent_ids=roles[r['person_id']]['equivalent_person_ids'])}
        examples=[r for r in examples if (r['person_id'],r['email']) not in bad]
    full_patterns=[p for d in known for p in scoped_patterns(examples,d)] if 'pattern' in methods else []
    people=reviewed_people(store,c,company_id,body.title_ids,body.match_mode,body.custom_titles,approved=True,limit=getattr(body,'contacts_per_company',2),only_person_id=target_person_id or getattr(body,'person_id',None),department=getattr(body,'department',()),seniority=getattr(body,'seniority',()))
    weights=scoring_weights()
    outputs=[]
    for person in people:
        requested_pid=person['person_id'];role=roles.get(requested_pid)
        pid=role['canonical_person_id'] if role else requested_pid
        result={'person_id':requested_pid,'canonical_person_id':pid,'identity_reconciliation':{k:role[k] for k in ('equivalent_person_ids','identity_evidence_ids','identity_confidence')} if role else {},'professional_name':person['name'],'company_id':company_id,'resolved_company_name':company,
                'employment_evidence':role['evidence'] if role else None,'candidate_company_domains':sorted(known),'selected_company_domain':None,
                'observed_professional_emails':[],'inferred_email_candidates':[],'learned_company_patterns':[],
                'ranked_candidates':[],'unresolved_conflicts':[],'research_methods_attempted':sorted(methods|{'reviewed_domain_resolution','reviewed_document_evidence','employment_reconciliation'}),
                'failed_or_blocked_methods':['external_reverse_search_not_enabled','mailbox_provider_not_dispatched'],'final_enrichment_status':'NOT_FOUND'}
        outputs.append(result)
        if requested_pid in conflicts or not role:
            result['unresolved_conflicts'].append('ambiguous professional identity or employment evidence')
            result['final_enrichment_status']='CONFLICTING_EVIDENCE';continue
        person_domains=eligible(domain_records,role)
        result['candidate_company_domains']=sorted(person_domains)
        result['employment_scope']={k:role[k] for k in ('business_unit','region')}
        if not person_domains:
            result['final_enrichment_status']='INSUFFICIENT_EVIDENCE';result['failed_or_blocked_methods'].append('reviewed_mail_domain_missing');continue
        by_address=defaultdict(list)
        for r in obs.get(pid,[]):by_address[r['email']].append(r)
        # Multiple different current reviewed addresses require human choice.
        if len(by_address)>1:
            result['observed_professional_emails']=[{'email':a,'classification':'CONFLICTING_EVIDENCE','evidence':rs,'mailbox_verification':'NOT_CHECKED'} for a,rs in sorted(by_address.items())]
            result['unresolved_conflicts'].append('multiple current reviewed professional addresses')
            result['final_enrichment_status']='CONFLICTING_EVIDENCE';continue
        ranked=[]
        for address,records in by_address.items():
            d=records[0]['domain']
            item={'email':address,'domain':d,'classification':source_tier(records,d,websites),'status':'observed','evidence':records,'domain_evidence':person_domains[d],
                  'origin_families':sorted({x['origin_family'] for x in records}),'mailbox_verification':'NOT_CHECKED','domain_validation':validations[d],
                  'pattern_confidence':'not_applicable','conflicts':[],'recency':recency(records)}
            if reverse_conflict(store,c,address,pid,company_id,equivalent_ids=role['equivalent_person_ids']):item['conflicts'].append('other current reviewed identity claims same address')
            if validations[d]['status'] in {'NO_MAIL_SERVICE','DOMAIN_NOT_FOUND'}:item['conflicts'].append('negative mail routing')
            if include_mailbox:
                from .contact_export import mailbox_assessment
                assessments=[m for r in records if (m:=mailbox_assessment(c,r['claim_id']))]
                if assessments:
                    status={m['contact_email_address_status'] for m in assessments}
                    if len(status)==1:item['mailbox_verification']=next(iter(status));item['mailbox_assessment']=assessments[0]
                    else:item['conflicts'].append('conflicting provider results')
                    if status&{'undeliverable','do_not_use'}:item['conflicts'].append('negative mailbox assessment')
            result['observed_professional_emails'].append(item)
            if item['conflicts']:result['unresolved_conflicts'].extend(item['conflicts'])
            else:ranked.append(item)
        if result['unresolved_conflicts']:
            result['final_enrichment_status']='CONFLICTING_EVIDENCE';continue
        if not ranked and 'pattern' in methods and 'generation' in methods and role['first'] and role['last']:
            for d in person_domains:
                if validations[d]['status'] in {'NO_MAIL_SERVICE','DOMAIN_NOT_FOUND'}:continue
                pats=scoped_patterns(examples,d,target=role,exclude_person=pid)
                result['learned_company_patterns'].extend(pats)
                occupied={r['email'] for other,rs in obs.items() if other!=pid for r in rs}
                for item in generate(role['first'],role['last'],d,pats,occupied,limit=limit):
                    if reverse_conflict(store,c,item['email'],pid,company_id,equivalent_ids=role['equivalent_person_ids']):continue
                    item.update(domain=d,domain_evidence=person_domains[d],business_unit=role['business_unit'],region=role['region'],domain_validation=validations[d],recency=recency([r for r in examples if r['claim_id'] in item['pattern_evidence_ids']]),generation_method='company_specific_reviewed_pattern')
                    ranked.append(item)
        if 'ranking' in methods:
            ranked=[ranking(x,weights) for x in ranked]
            ranked.sort(key=lambda x:(TIER[x['classification']],-x['ranking_score'],x['email']))
        else:ranked.sort(key=lambda x:x['email'])
        ranked=ranked[:limit]
        result['ranked_candidates']=ranked
        result['inferred_email_candidates']=[r for r in ranked if r['status']=='inferred']
        if ranked:
            result['final_enrichment_status']=ranked[0]['classification'];result['selected_company_domain']=ranked[0]['domain']
        elif not by_address:result['final_enrichment_status']='INSUFFICIENT_EVIDENCE'
    from .company_identity import corporate_context
    return {'company_id':company_id,'company':company,'status':'evaluated','people':outputs,'reviewed_website_domains':sorted(websites),'corporate_identity_context':corporate_context(store,c,company_id),
            'patterns':full_patterns,'domain_history':domain_records,'domains':[{'domain':d,'evidence':ev,'validation':validations[d]} for d,ev in sorted(known.items())],
            'diagnostics':{'current_reviewed_roles':len(roles),'entity_conflicts':len(conflicts),'reviewed_email_observations':sum(map(len,obs.values())),
                'patterns_learned':len(full_patterns),'domains_resolved':len(known),'candidate_count':sum(len(p['ranked_candidates']) for p in outputs),'inferred_candidates':sum(len(p['inferred_email_candidates']) for p in outputs),'unresolved_people':sum(not p['ranked_candidates'] for p in outputs)}}

def locked(c):
    if c.dialect.name=='postgresql':
        c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
        c.execute(text('SELECT pg_advisory_xact_lock(726104022)'))

def refresh_request(store,request_id,*,dns_enabled=None,dns_resolver=None):
    """Finite production worker stage; cache actual DNS only and persist aggregate
    receipts. No provider calls; no inferred addresses or raw contact logs.
    """
    from .demand import requests,results,LeadRequest
    from .contact_queue import wakes
    start=time.monotonic()
    from .research_controls import active,fixture_dns
    if dns_resolver is not None and not fixture_dns():raise PermissionError('Fixture DNS requires isolated replay context')
    if dns_enabled is None:dns_enabled=os.environ.get('KW_EMAIL_DNS_ENABLED')=='1'
    dns_enabled=dns_enabled and active('domain_validation')
    def active(c,lock=False):
        q=select(wakes.c.state).where(wakes.c.request_id==request_id)
        if lock and c.dialect.name=='postgresql':q=q.with_for_update()
        return c.execute(q).scalar_one_or_none() in {'pending','queued','discovering'}
    with store.engine.connect() as c:
        if not active(c):return {'state':'cancelled_or_missing'}
        r=c.execute(select(requests).where(requests.c.id==request_id)).mappings().one()
        body=LeadRequest.model_validate_json(r['request_json'])
        ids=c.execute(select(results.c.entity_id).where(results.c.request_id==request_id).order_by(results.c.entity_id).limit(200)).scalars().all()
        allowed=set()
        for cid in ids:allowed.update(domains(store,c,cid))
        missing=[d for d in sorted(allowed) if not mail_routing.cached(c,d)]
    checks={}
    if dns_enabled:
        # Bounds across one wake. Parallel domain-only validation, no per-person query.
        for offset in range(0,min(len(missing),20),4):
            with store.engine.connect() as c:
                if not active(c):break
                still_allowed=set()
                for cid in ids:still_allowed.update(domains(store,c,cid))
            batch=[d for d in missing[offset:offset+4][:20-offset] if d in still_allowed]
            if not batch:continue
            with ThreadPoolExecutor(max_workers=4) as pool:
                answers=list(pool.map(lambda d:mail_routing.check_with_policy(d,enabled=True,resolver=dns_resolver,supplementary=os.environ.get('KW_EMAIL_DNS_POLICY_SIGNALS')=='1'),batch))
            checks.update(zip(batch,answers))
    counts=Counter()
    for cid in ids:
        with store.engine.begin() as c:
            locked(c)
            if not active(c,lock=True):break
            if store.blocked(c,cid):continue
            for d in domains(store,c,cid):
                if d in checks:mail_routing.save(c,d,checks[d])
            company_start=time.monotonic()
            p=project(store,c,cid,body)
            c.execute(delete(pattern_receipts).where(pattern_receipts.c.company_id==cid))
            c.execute(delete(research_receipts).where(research_receipts.c.request_id==request_id,research_receipts.c.company_id==cid))
            stamp=utcnow();expiry=stamp+timedelta(days=7)
            for pattern in p['patterns']:
                insert_once(c,pattern_receipts,{'id':key('email_pattern',[cid,pattern['domain'],pattern['pattern'],pattern.get('business_unit'),pattern.get('region')]),'company_id':cid,'domain':pattern['domain'],'pattern':pattern['pattern'],'evidence_json':json.dumps(pattern,sort_keys=True),'computed_at':stamp,'expires_at':expiry})
            summary=p.get('diagnostics',{}).copy()
            summary['statuses']=dict(Counter(x['final_enrichment_status'] for x in p['people']))
            summary['dns_statuses']=dict(Counter(x['validation']['status'] for x in p['domains']))
            summary['research_cost_cents']=0;summary['cost_scope']='local graph and DNS only'
            summary['projection_seconds']=round(time.monotonic()-company_start,6)
            summary['research_methods']=['reviewed_domain_resolution','reviewed_document_evidence','employment_reconciliation','pattern','generation','local_reverse','ranking','dns_cache']
            insert_once(c,research_receipts,{'id':key('email_enrichment',[request_id,cid]),'request_id':request_id,'company_id':cid,'summary_json':json.dumps(summary,sort_keys=True),'computed_at':stamp,'expires_at':expiry})
            counts['companies']+=1;counts['patterns']+=len(p['patterns']);counts['people']+=len(p['people'])
    with store.engine.begin() as c:
        for t in (pattern_receipts,research_receipts):c.execute(delete(t).where(t.c.expires_at<=utcnow()))
        mail_routing.prune(c)
    return {'state':'completed','counts':dict(counts),'dns_checks_attempted':len(checks),'dns_cache_hits':len(allowed)-len(missing),'dns_budget_exhausted':dns_enabled and len(missing)>20,'elapsed_seconds':round(time.monotonic()-start,3),'research_cost_cents':0}

def summary(c,request_id):
    rows=c.execute(select(research_receipts.c.summary_json).where(research_receipts.c.request_id==request_id,research_receipts.c.expires_at>utcnow())).scalars().all()
    data=[json.loads(v) for v in rows]
    dns=Counter();statuses=Counter()
    for r in data:
        dns.update(r.get('dns_statuses',{}));statuses.update(r.get('statuses',{}))
    return {'company_receipts':len(rows),'patterns_learned':sum(r.get('patterns_learned',0) for r in data),
            'ranked_candidates':sum(r.get('candidate_count',0) for r in data),
            'inferred_candidates':sum(r.get('inferred_candidates',0) for r in data),
            'domains_resolved':sum(r.get('domains_resolved',0) for r in data),
            'reviewed_email_observations':sum(r.get('reviewed_email_observations',0) for r in data),
            'entity_conflicts':sum(r.get('entity_conflicts',0) for r in data),
            'unresolved_people':sum(r.get('unresolved_people',0) for r in data),
            'dns_statuses':dict(dns),'statuses':dict(statuses),
            'projection_seconds':round(sum(r.get('projection_seconds',0) for r in data),6),
            'research_cost_cents':0,'cost_scope':'local projection only; excludes acquisition'}
