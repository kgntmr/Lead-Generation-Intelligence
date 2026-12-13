from datetime import date
import json, math
from sqlalchemy import select
from .store import claims

def assess(record, as_of=None):
    as_of=as_of or date.today()
    if record.get('status') in {'dissolved','liquidated','inactive'}:return 'ineligible',['inactive legal entity']
    if record.get('country') and record['country']!='IE':return 'ineligible',['outside target geography']
    if record.get('sector') and record['sector'] not in {'manufacturing','distribution','wholesale'}:return 'ineligible',['outside target sector']
    if not record.get('country') or not record.get('sector'):return 'provisional',['operating location or activity unconfirmed']
    unavailable=record.get('turnover_unavailable')
    if unavailable=='abridged_accounts':return 'provisional',['turnover unavailable: abridged accounts']
    if unavailable=='unlimited_no_accounts':return 'provisional',['turnover unavailable: unlimited company files no accounts']
    if unavailable:return 'provisional',['turnover unavailable from free public sources']
    try:
        rev,lo,hi=map(float,(record['turnover_eur'],record['employees_min'],record['employees_max']))
        period=date.fromisoformat(record['period_end']); headcount=date.fromisoformat(record['headcount_date'])
        if not all(map(math.isfinite,(rev,lo,hi))) or lo<0 or hi<lo or not lo.is_integer() or not hi.is_integer() or rev<0 or period>as_of or headcount>as_of:raise ValueError()
    except (KeyError,ValueError,TypeError):return 'provisional',['missing or invalid financial evidence']
    if not record.get('scope') or record.get('scope')!=record.get('employee_scope') or record['scope']!='legal_entity':return 'provisional',['reporting scopes incompatible or unreviewed']
    if not record.get('reviewed'):return 'provisional',['financial evidence not reviewed']
    if (as_of-period).days>730 or (as_of-headcount).days>365:return 'stale',['financial or employment evidence stale']
    if rev<5_000_000 or hi<20 or lo>249:return 'ineligible',['financial or headcount threshold not met']
    if lo<20 or hi>249:return 'provisional',['employee interval overlaps threshold']
    return 'qualified',[]

REASON_CODES={
    'inactive legal entity':'inactive','outside target geography':'outside_geography','outside target sector':'outside_sector',
    'operating location or activity unconfirmed':'activity_unconfirmed','missing or invalid financial evidence':'financial_evidence_missing',
    'reporting scopes incompatible or unreviewed':'scope_incompatible','financial evidence not reviewed':'evidence_unreviewed',
    'financial or employment evidence stale':'evidence_stale','financial or headcount threshold not met':'threshold_not_met',
    'employee interval overlaps threshold':'headcount_overlaps_threshold','no accepted qualification evidence':'no_accepted_evidence',
    'conflicting accepted qualification observations':'conflicting_evidence','suppressed':'suppressed',
    'turnover unavailable: abridged accounts':'turnover_unavailable_abridged',
    'turnover unavailable: unlimited company files no accounts':'unlimited_no_accounts',
    'turnover unavailable from free public sources':'turnover_unavailable_free_sources'}

def reason_codes(reasons):
    return [REASON_CODES.get(r,'other') for r in reasons]

def assessment_for(store,c,entity_id):
    out=_assessment_for(store,c,entity_id);out['reason_codes']=reason_codes(out['reasons']);return out

def _assessment_for(store,c,entity_id):
    if store.blocked(c,entity_id):return {'status':'suppressed','reasons':['suppressed']}
    observations=list(c.execute(select(claims).where(claims.c.subject_id==entity_id,claims.c.predicate=='qualification_evidence',claims.c.status=='accepted')).mappings())
    from .intelligence import current
    observations=[r for r in observations if current(r)]
    if not observations:return {'status':'provisional','reasons':['no accepted qualification evidence']}
    values={r['value_json'] for r in observations}
    if len(values)!=1:return {'status':'provisional','reasons':['conflicting accepted qualification observations']}
    record=json.loads(next(iter(values)));record['reviewed']=True
    status,reasons=assess(record);return {'status':status,'reasons':reasons,'evidence_ids':[r['id'] for r in observations]}
