"""Owner-only, bounded research metadata and professional evidence projection."""
import json,re
from datetime import date
from sqlalchemy import and_,func,or_,select
from . import market_research_store as r
from . import sales_store as s
from .sales_import import public_url,channel_value,BAD,ACTIVE,ID

def evidence(row):
    raw=json.loads(row['payload_json'])
    val=json.loads(raw['value_json'])
    if not isinstance(val,dict):val={}
    return raw,val

def source(raw,v):
    return {'source':raw.get('locator') if public_url(raw.get('locator')) else None,
            'checked':v.get('checked'),'period':str(v.get('as_of') or '')[:500],
            'basis':v.get('basis') or 'unspecified','status':raw.get('status')}

def text(v,limit=500):
    return v[:limit] if isinstance(v,str) else None

def hypothesis(row,raw,v):
    """Retain uncertain evidence, expose address only for explicitly current exact employer."""
    p=v.get('reported')
    if not isinstance(p,dict):return {'tier':'Unclassified','address':None,'evidence':source(raw,v)}
    # The claim itself binds the stable person ID; older predictions store a
    # prospect seed as target_id or omit it, not a second stable identity.
    target=p.get('target_id')
    exact=(p.get('domain_scope')=='current_exact' and p.get('identity_status') in ('probable','current') and p.get('employer_id')==row['object_id']
           and (not ID.fullmatch(str(target)) or target==row['subject_id']))
    if p.get('tier')=='P0.3B' and p.get('identity_status')!='current':exact=False
    safe=exact and p.get('tier') in ('P0.3B','P0.3C') and p.get('status')=='PREDICTED - NOT VERIFIED' and not BAD.search(str(p.get('caveats',''))+' '+str(v.get('caveat',''))) and raw.get('status') in (ACTIVE|{'inferred'})
    return {'address':channel_value('email',p.get('address')) if safe else None,
            'tier':text(p.get('tier'),32),'pattern':text(p.get('pattern'),120),'rank':p.get('rank') if type(p.get('rank')) is int else None,
            'scope':text(p.get('domain_scope'),80),'identity':text(p.get('identity_status'),80),'mx':text(p.get('mx_result'),80),
            'status':'Unverified hypothesis','evidence':source(raw,v)}

def visible_claims(version,ident):
    return select(r.claims).where(r.claims.c.version==version,r.claims.c.subject_id==ident,
        or_(r.claims.c.status.in_(ACTIVE),and_(r.claims.c.predicate=='predicted_work_email',r.claims.c.basis=='predicted',r.claims.c.status=='inferred')),
        or_(r.claims.c.object_id.is_(None),~r.claims.c.object_id.in_(select(s.blocks.c.id))),
        ~r.claims.c.subject_id.in_(select(s.blocks.c.id)))

def summary(c,ident,version):
    out={'classification':{},'roles':[],'profiles':[],'hypotheses':[],'technology':[],'company_context':[],'historical_contact_claims':0}
    row=c.execute(select(r.nodes).where(r.nodes.c.id==ident,r.nodes.c.version==version)).mappings().first()
    if not row:return out
    out['classification']={**json.loads(row['classification_json']),'employees':[row['employees_low'],row['employees_high']],'revenue_eur':[row['revenue_low'],row['revenue_high']]}
    q=visible_claims(version,ident).where(r.claims.c.predicate.in_(['candidate_role','professional_profile','predicted_work_email','technology_intelligence','technology','erp_system','erp_project','reported_work_email','listed_mobile','direct_office_phone','office_phone','general_inbox','department_phone','website','activity','location'])).order_by(r.claims.c.checked.desc(),r.claims.c.id).limit(250)
    for claim in c.execute(q).mappings():
        raw,v=evidence(claim);p=claim['predicate'];value=v.get('reported');ev=source(raw,v)
        if p=='candidate_role':
            title=text(v.get('title') or value,240)
            if title:
                co=c.execute(select(r.nodes.c.label).where(r.nodes.c.id==claim['object_id'],r.nodes.c.version==version)).scalar_one_or_none()
                out['roles'].append({'title':title,'company':co,'company_id':claim['object_id'],'evidence':ev})
        elif p=='professional_profile' and public_url(value) and v.get('basis') in ('observed','corroborated','historical'):
            host=__import__('urllib.parse',fromlist=['urlsplit']).urlsplit(value).hostname
            if host=='linkedin.com' or (host and host.endswith('.linkedin.com')):out['profiles'].append({'url':value,'evidence':ev})
        elif p=='predicted_work_email':
            out['hypotheses'].append(hypothesis(claim,raw,v))
        elif p in ('technology_intelligence','technology','erp_system','erp_project'):
            data={k:text(value.get(k)) for k in ('category','product','scope','state','summary')} if isinstance(value,dict) else {'product':text(value)}
            out['technology'].append({**data,'evidence':ev})
        elif p in ('office_phone','general_inbox','department_phone','website','activity','location') and row['kind']=='research_company':
            if isinstance(value,str) and v.get('basis') in ('observed','corroborated') and not BAD.search(str(v.get('caveat',''))):
                out['company_context'].append({'kind':p,'value':value[:500],'evidence':ev})
        elif p in ('reported_work_email','listed_mobile','direct_office_phone') and v.get('basis')=='historical':out['historical_contact_claims']+=1
    return out

def company_match(f):
    n=r.nodes
    cond=[n.c.kind=='research_company',~n.c.id.in_(select(s.blocks.c.id))]
    if f.industry:cond.append(n.c.industry_tags.contains('|'+f.industry.casefold()+'|',autoescape=True))
    for k,col,op in [('min_employees',n.c.employees_low,'min'),('max_employees',n.c.employees_high,'max'),('min_revenue',n.c.revenue_low,'min')]:
        v=getattr(f,k)
        if v is not None:cond.append(col>=v if op=='min' else col<=v)
    return and_(*cond)
