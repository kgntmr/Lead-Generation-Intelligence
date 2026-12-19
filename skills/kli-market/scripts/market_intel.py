"""Offline market intelligence; reviewed observations and research hypotheses, not buying authority."""
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

import segments
import people_links
import metrics

FIELDS = {'market_source_review', 'buyer_role_hypothesis', 'market_trigger',
          'technology_intelligence', 'market_fit_assessment', 'market_company_link'}
AXES = {'profile_fit', 'technology_fit', 'commercial_opportunity',
        'decision_maker_coverage', 'contact_evidence_quality'}
ROLES = {'executive_sponsor', 'economic_buyer', 'finance_owner', 'operational_stakeholder',
         'technical_evaluator', 'procurement', 'internal_champion', 'end_user'}
TRIGGERS = {'erp_migration', 'reporting_hiring', 'finance_hiring', 'leadership_change',
            'expansion', 'acquisition', 'tender', 'digital_transformation', 'cost_efficiency',
            'technology_adoption', 'financial_event', 'other'}
TECH = {'erp', 'accounting', 'reporting_bi', 'spreadsheet', 'warehouse', 'crm',
        'integration', 'data_platform', 'other'}
LINKS = {'supplier', 'customer', 'distributor', 'erp_partner', 'parent', 'subsidiary',
         'association_member', 'auditor', 'documented_project'}
OUTCOMES = {'found', 'no_result', 'blocked', 'limited', 'conflicting', 'historical_only'}
SOURCE_FAMILIES = {'employer', 'trade_directory', 'association', 'exhibition', 'supplier',
                   'partner', 'official_registry', 'filing', 'tender', 'job_posting',
                   'trade_press', 'archive', 'professional_profile', 'other'}
CHANNELS = {'listed_mobile': 'named_mobile', 'reported_work_email': 'published_email',
            'direct_office_phone': 'direct_office', 'predicted_work_email': 'email_hypothesis'}
ACTIVE = {'observed', 'accepted', 'pending', 'inferred'}
OBSERVED = {'observed', 'corroborated'}
EVIDENCE = OBSERVED | {'historical', 'conflicting'}


def require(test, msg):
    if not test:
        raise ValueError(msg)


def day(value):
    return dt.date.fromisoformat(value)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def public_url(value):
    u = urlsplit(value)
    return u.scheme == 'https' and u.hostname and '.' in u.hostname and not u.username and not u.password


def validate(field, kind, other, value, url, resolve):
    """Enforce structural scope; factual accuracy remains a human source-review obligation."""
    r = value['reported']
    b = value['basis']
    require(isinstance(r, dict) and text(r.get('summary')), 'Market intelligence summary required')
    require(r.get('source_reviewed') is True or (field == 'market_source_review' and
            r.get('outcome') in {'blocked', 'limited', 'no_result'} and
            r.get('source_reviewed') is False), 'Actual source review required')
    if field == 'buyer_role_hypothesis':
        require(kind == 'research_person' and other == 'research_company' and b == 'inferred',
                'Buying roles are scoped hypotheses, not verified authority')
        require(r.get('role') in ROLES and r.get('confidence') in {'low', 'medium', 'high'} and
                text(r.get('profile')) and text(r.get('basis_role')) and text(r.get('gap')),
                'Role hypothesis needs a profile, title evidence and a gap')
        require(r.get('alternate_role') is None or r['alternate_role'] in ROLES, 'Invalid alternate role')
    else:
        require(kind == 'research_company', 'Market intelligence must be company-scoped')
        require(other is None or field in {'market_source_review', 'market_company_link'},
                'Unexpected relationship')
        if field == 'market_source_review':
            require(other in (None, 'research_person') and b == 'observed', 'Invalid source audit scope')
            require(r.get('family') in SOURCE_FAMILIES and r.get('outcome') in OUTCOMES and
                    text(r.get('method')) and text(r.get('attempt_id')), 'Invalid source review')
            require(public_url(r.get('source_root', '')) and
                    urlsplit(r['source_root']).hostname == urlsplit(url).hostname,
                    'Source root must match actual reviewed publisher')
            require(type(r.get('seconds')) is int and 0 <= r['seconds'] <= 86400 and
                    type(r.get('queries')) is int and 0 <= r['queries'] <= 1000, 'Actual effort required')
            require(isinstance(r.get('sectors'), list) and all(text(x) for x in r['sectors']),
                    'Source sectors required')
            require(isinstance(r.get('next_step'), str), 'Next source action required')
        elif field == 'market_trigger':
            require(b in EVIDENCE and r.get('type') in TRIGGERS and
                    r.get('strength') in {'strong', 'medium', 'weak'}, 'Invalid documented trigger')
            require(day(r['event_date']) <= day(value['checked']) and day(r['event_date']) <= day(r['expires_on']),
                    'Invalid event and expiry dates')
            require(text(r.get('relevance')) and text(r.get('interpretation')),
                    'Separate observed event from commercial interpretation')
        elif field == 'technology_intelligence':
            require(b in EVIDENCE and r.get('category') in TECH and text(r.get('product')) and
                    r.get('state') in {'current_use', 'historical_use', 'migration', 'job_requirement',
                                      'evaluation', 'unclear'} and text(r.get('scope')),
                    'Invalid technology observation')
            require(not (b == 'historical' and r['state'] == 'current_use'), 'Historical is not current use')
        elif field == 'market_fit_assessment':
            require(other is None and b == 'inferred' and text(r.get('profile')), 'Assessment is profile-scoped inference')
            require(set(r.get('axes', {})) == AXES, 'All axes required; unknown is 0/0')
            for axis, a in r['axes'].items():
                require(type(a.get('earned')) is int and type(a.get('known')) is int and
                        0 <= a['earned'] <= a['known'] <= 100 and isinstance(a.get('evidence'), list) and
                        all(text(x) for x in a['evidence']) and (a['known'] == 0 or bool(a['evidence'])) and
                        text(a.get('reason')), 'Invalid axis, evidence or missing weight')
            require(text(r.get('next_step')), 'Assessment next action required')
        elif field == 'market_company_link':
            require(other == 'research_company' and b in EVIDENCE and r.get('type') in LINKS,
                    'Only documented business relationships')
            require(text(r.get('scope')), 'Relationship scope required')
    return r


def inventory(c, on):
    """Read only, including legacy graph archives; no contact values included."""
    today = day(on)
    active = dict(c.execute("select id,kind from entities where not exists(select 1 from suppressions where entity_id=entities.id)"))
    companies = segments.companies(c)
    rows = []
    for sub,obj,p,raw,url,status in c.execute("select subject_id,object_id,predicate,value_json,locator,status from claims"):
        if sub not in active or (obj and obj not in active) or status not in ACTIVE:
            continue
        v = json.loads(raw)
        if not people_links.visible(c,v):
            continue
        rows.append((sub,obj,p,v,url))
    return today, active, companies, rows


def fresh(v,today):
    try:
        return v.get('basis') in OBSERVED and day(v['checked']) <= today <= day(v['review_due'])
    except (ValueError, KeyError, TypeError):
        return False


def observed_channel(v,field,today):
    if not fresh(v,today) or not metrics.channel(metrics.FIELDS[field],v.get('reported')):
        return False
    r=v.get('reported')
    if isinstance(r,dict) and any(r.get(k) for k in ('restricted','shared','suppressed','wrong_employer','historical','ambiguous')):
        return False
    return True


def source_registry(c,on):
    today, active, companies, rows = inventory(c,on)
    groups=defaultdict(list)
    evidence=defaultdict(set)
    for sub,obj,p,v,url in rows:
        if p in CHANNELS and p != 'predicted_work_email' and active.get(sub)=='research_person' and observed_channel(v,p,today):
            evidence[url].add((sub,obj,CHANNELS[p]))
        if p=='market_source_review':
            r=v['reported']
            if isinstance(r,dict):
                groups[(r['source_root'],r['family'])].append((sub,obj,r,v,url))
    results=[]
    for (root,family), items in sorted(groups.items()):
        # Stable actual attempt IDs deduplicate repeated snapshots, not distinct cost-bearing attempts.
        unique={}
        for sub,obj,r,v,url in items:
            key=(sub,obj,r['attempt_id'],url)
            if key not in unique or v['checked'] > unique[key][3]['checked']:
                unique[key]=(sub,obj,r,v,url)
        items=list(unique.values())
        targets={(sub,obj) for sub,obj,*_ in items}
        gains=defaultdict(set)
        for sub,obj,r,v,url in items:
            if r['outcome']=='found' and r['source_reviewed'] and obj:
                for person,company,channel in evidence[url]:
                    if person==obj and company==sub:
                        gains[channel].add(obj)
        results.append(dict(source_root=root,family=family,attempts=len(items),distinct_targets=len(targets),
            companies=len({x[0] for x in items}),sectors=sorted({s for _,_,r,_,_ in items for s in r['sectors']}),
            outcomes=dict(Counter(r['outcome'] for _,_,r,_,_ in items)),
            reviewed_pages=len({url for _,_,r,_,url in items if r['source_reviewed']}),
            observed_channel_people={k:len(v) for k,v in gains.items()},
            seconds=sum(r['seconds'] for _,_,r,_,_ in items),queries=sum(r['queries'] for _,_,r,_,_ in items),
            last_checked=max(v['checked'] for _,_,_,v,_ in items),
            next_steps=sorted({r['next_step'] for _,_,r,_,_ in items if r['next_step']})))
    return dict(sources=results, warning='Reviewed evidence yield, not net-new gains or deliverability. No reviewed activity is not a zero-yield source.')


def classifications(c,profile):
    tables={r[0] for r in c.execute("select name from sqlite_master where type='table'")}
    profiles=segments.latest(c,'market_profiles','name') if 'market_profiles' in tables else {}
    records=segments.latest(c,'market_segments','company') if 'market_segments' in tables else {}
    require(profile in profiles and profiles[profile]['state']=='active', 'Active market profile required')
    return profiles[profile],records


def report(c,on,profile,limit=25):
    today,active,companies,rows=inventory(c,on)
    p,cls=classifications(c,profile)
    require(1<=limit<=100,'limit must be 1..100')
    by_company=defaultdict(list)
    for sub,obj,pred,v,url in rows:
        company=sub if sub in companies else obj if obj in companies else None
        if company:by_company[company].append((sub,obj,pred,v,url))
    groups=defaultdict(Counter)
    details=[]
    for cid,label in companies.items():
        s=cls.get(cid,{})
        screen=segments.screen(s,p)
        cr=by_company[cid]
        # Titles are a research signal; only profile-aligned role evidence feeds the queue.
        role_words={x.casefold().replace('.',' ') for x in p['roles']}
        def relevant(v):
            title=str(v.get('title',v.get('reported',''))).casefold()
            concept=str(v.get('concept','')).casefold().replace('.',' ')
            return any(x in title or x==concept for x in role_words)
        role_people={sub for sub,obj,pred,v,url in cr if pred=='candidate_role' and fresh(v,today) and relevant(v)}
        channels={name:{sub for sub,obj,pred,v,url in cr if pred==field and observed_channel(v,field,today) and sub in role_people}
                  for field,name in CHANNELS.items() if field!='predicted_work_email'}
        triggers={}
        for _,_,pred,v,url in cr:
            r=v.get('reported')
            if pred=='market_trigger' and fresh(v,today) and day(r['event_date'])<=today<=day(r['expires_on']):
                triggers[(r['type'],r['event_date'],r['summary'])]=dict(type=r['type'],event_date=r['event_date'],
                    expires_on=r['expires_on'],strength=r['strength'],summary=r['summary'],source=url,interpretation=r['interpretation'])
        buyer=[dict(person_id=sub,role=v['reported']['role'],confidence=v['reported']['confidence'],
                    source=url, gap=v['reported']['gap']) for sub,obj,pred,v,url in cr
               if pred=='buyer_role_hypothesis' and v['reported']['profile']==profile and sub in role_people and
               v.get('review_due','')>=on and v.get('checked','')<=on]
        tech=[dict(v['reported'],source=url,basis=v['basis'],review_due=v.get('review_due')) for _,_,pred,v,url in cr
              if pred=='technology_intelligence']
        assessments=[(v['checked'],v['reported']) for _,_,pred,v,_ in cr if pred=='market_fit_assessment'
                     and v['reported']['profile']==profile and v.get('review_due','')>=on and v['checked']<=on]
        assessment=max(assessments,key=lambda x:x[0])[1] if assessments else None
        gaps=[]
        if screen.startswith(('Unclassified','Review','No matching')):gaps.append('qualification')
        if not role_people:gaps.append('role')
        if not channels['named_mobile']:gaps.append('mobile')
        if not channels['published_email']:gaps.append('published_email')
        if not any(t.get('state') in ('current_use','migration','evaluation') and t['basis'] in OBSERVED and t.get('review_due','')>=on for t in tech):gaps.append('technology')
        if not triggers:gaps.append('trigger_scan')
        tags=s.get('industries') or ['Unclassified']
        for tag in tags:
            groups[tag]['companies']+=1
            groups[tag][screen]+=1
            for gap in gaps:groups[tag]['gap_'+gap]+=1
        details.append(dict(company_id=cid,company=label,screen=screen,industries=tags,
            recent_role_evidence_people=len(role_people),observed_channel_people={k:len(v) for k,v in channels.items()},
            gaps=gaps,buyer_hypotheses=buyer,technology=tech,active_triggers=sorted(triggers.values(),key=lambda x:({'strong':0,'medium':1,'weak':2}[x['strength']], x['expires_on'],x['type'])),assessment=assessment))
    def rank(x):
        excluded=x['screen'].startswith(('Outside','No matching'))
        return (excluded, 'mobile' not in x['gaps'], 'published_email' not in x['gaps'], -len(x['gaps']),x['company_id'])
    return dict(profile=profile,companies=len(details),by_industry={k:dict(v) for k,v in groups.items()},
                research_queue=sorted((x for x in details if not x['screen'].startswith(('Outside','No matching'))),key=rank)[:limit],
                warning='Graph coverage only, not market share or total addressable market. Recent evidence is not confirmed current employment, authority, permission, or reachability. Industry tags overlap. Scores retain known weight and hypotheses.')


def overlap(a,b):
    if not a or not b:return False
    return (a[1] is None or a[1]>=b[0]) and (b[1] is None or b[1]>=a[0])


def lookalikes(c,on,profile,seed,limit=10):
    today,active,companies,rows=inventory(c,on)
    p,cls=classifications(c,profile)
    require(seed in companies and seed in cls and 1<=limit<=100,'Resolved classified seed and valid limit required')
    tech=defaultdict(set)
    for sub,obj,pred,v,url in rows:
        if pred=='technology_intelligence' and fresh(v,today) and v['reported']['state']=='current_use':
            tech[sub].add(v['reported']['product'].casefold())
    s=cls[seed]
    candidates=[]
    for cid,t in cls.items():
        if cid==seed or cid not in companies:continue
        screen=segments.screen(t,p)
        if screen.startswith(('Outside','No matching')):continue
        tags=set(s['industries'])&set(t['industries'])
        if not tags:continue
        matches=['industry:'+x for x in sorted(tags)]
        for field in ('employees','revenue_eur'):
            if overlap(s.get(field),t.get(field)):matches.append(field+':reported_ranges_overlap')
        matches+=['technology:'+x for x in sorted(tech[seed]&tech[cid])]
        if s.get('subindustry')==t.get('subindustry'):matches.append('subindustry')
        candidates.append(dict(company_id=cid,company=companies[cid],screen=screen,matching_dimensions=matches,
                               sources=t.get('sources',[]),next_step='Independently verify size, geography, roles and contact coverage'))
    candidates.sort(key=lambda x:(-len(x['matching_dimensions']),x['company_id']))
    return dict(seed=seed,profile=profile,known_candidates=candidates[:limit],
        search_dimensions=dict(industries=s['industries'],subindustry=s['subindustry'],employees=s.get('employees'),
            revenue_eur=s.get('revenue_eur'),technology=sorted(tech[seed])),
        warning='Similarity is not qualification. Search dimensions are a plan for new public-source discovery, not discovered companies.')


def paths(c,on,seed,limit=25):
    today,active,companies,rows=inventory(c,on)
    require(seed in companies and 1<=limit<=100,'Resolved company required')
    adjacency=defaultdict(list)
    for sub,obj,pred,v,url in rows:
        if pred=='market_company_link' and sub in companies and obj in companies and sub!=obj and v['basis'] in OBSERVED|{'historical'}:
            edge=dict(subject=sub,object=obj,type=v['reported']['type'],source=url,basis=v['basis'],period=v['as_of'])
            adjacency[sub].append((obj,edge)); adjacency[obj].append((sub,edge))
    # Professional edges with two documented business contexts may guide company research only.
    for r in people_links.records(c):
        ids=r['context_company_ids']
        if r['category']=='documented' and len(ids)==2 and r['basis'] in OBSERVED|{'historical'}:
            a,b=ids
            edge=dict(subject=a,object=b,type='documented_professional_context',source=r['source'],basis=r['basis'],period=r['as_of'])
            adjacency[a].append((b,edge));adjacency[b].append((a,edge))
    found={}
    for mid,e in sorted(adjacency[seed],key=lambda x:(x[0],x[1]['source'])):
        found.setdefault(mid,[e])
        for end,f in sorted(adjacency[mid],key=lambda x:(x[0],x[1]['source'])):
            if end!=seed and end!=mid and end not in found:found[end]=[e,f]
    # Prefer direct path over previously found indirect path.
    for end,e in adjacency[seed]:found[end]=[e]
    result=[dict(company_id=k,company=companies[k],edges=v) for k,v in found.items()]
    return dict(seed=seed,paths=sorted(result,key=lambda x:(len(x['edges']),x['company_id']))[:limit],
                warning='Research paths only; historical edges may be stale. No introduction, acquaintance, contract, intent or direct relationship inferred from a multi-hop path.')
