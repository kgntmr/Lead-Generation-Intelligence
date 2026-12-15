"""Evidence-backed 57-column compatibility export. Read-only private projection."""
import csv, io, json, re
from datetime import datetime, timezone
from urllib.parse import urlsplit
from sqlalchemy import select
from .store import entities, claims, snapshots, sources, now
from .professional import fresh, reviewed_people
from .qualification import assessment_for
from .titles import linkedin_reference
from .enrichment import named_email
from .contact_policy import claim_allowed
import phonenumbers

FIELDS=(
'contact_first_name contact_last_name contact_job_title contact_location_country contact_location_city contact_industry contact_seniority contact_linkedin_headline contact_email_address contact_email_address_status contact_phone_number company_name company_domain company_description company_employees_range_start company_employees_range_end company_industry company_type contact_linkedin_profile_url company_linkedin_url company_phone_number contact_phone_extension contact_phone_type contact_phone_status contact_phone_evidence_id department_phone_number company_email_address department_email_address company_contact_page_url best_contact_channel contact_display_name canonical_person_id canonical_company_id company_cro_number company_legal_name company_business_address company_turnover_eur company_financial_period_end company_financial_scope company_employee_scope company_employee_observed_on company_qualification_status company_qualification_reason contact_role_concept_id contact_title_match_type contact_role_status contact_role_checked_at contact_email_origin contact_mailbox_provider contact_mailbox_checked_at contact_email_catch_all contact_profile_checked_at lead_priority commercial_signal field_evidence_refs request_id export_checked_at'
).split()

def fixed_line(raw):
    if not isinstance(raw,str) or len(raw)>100:return None
    try:
        p=phonenumbers.parse(raw,'IE')
        if not phonenumbers.is_valid_number(p) or p.country_code!=353 or phonenumbers.number_type(p)!=phonenumbers.PhoneNumberType.FIXED_LINE:return None
        return phonenumbers.format_number(p,phonenumbers.PhoneNumberFormat.E164),p.extension or ''
    except phonenumbers.NumberParseException:return None

def company_profile(url):
    try:
        p=urlsplit(url)
        if p.scheme=='https' and p.hostname in {'www.linkedin.com','linkedin.com','ie.linkedin.com'} and not p.username and not p.password and p.port in (None,443) and re.fullmatch(r'/company/[A-Za-z0-9._-]{2,200}/?',p.path):
            return 'https://www.linkedin.com'+p.path.rstrip('/')
    except (ValueError,TypeError):pass
    return None

def accepted(c,subject,predicate,object_id=None,days=60):
    q=select(claims).where(claims.c.subject_id==subject,claims.c.predicate==predicate,claims.c.status=='accepted')
    q=q.where(claims.c.object_id.is_(None) if object_id is None else claims.c.object_id==object_id)
    return [dict(r) for r in c.execute(q).mappings() if fresh(r,days) and claim_allowed(c,r)]

def unique(rows):
    if not rows:return None,None
    vals={r['value_json'] for r in rows}
    return (json.loads(rows[0]['value_json']),rows[0]) if len(vals)==1 else (None,None)

def provenance(c,r):
    src=c.execute(select(sources.c.url,snapshots.c.retrieved_at).join(snapshots,sources.c.id==snapshots.c.source_id).where(snapshots.c.id==r['snapshot_id'])).mappings().one()
    from .discovery_scope import split_locator
    document,locator=split_locator(r['locator'])
    return {'claim_id':r['id'],'url':document or src['url'],'observed_at':r['observed_at'],'locator':locator}

def project_company(store,c,company_id,body,request_id,*,enhanced=None,person_id=None):
    """No personal field unless explicitly reviewed; conflicts abstain."""
    person_id=person_id or getattr(body,'person_id',None)
    if store.blocked(c,company_id) or (person_id and store.blocked(c,person_id,company_id)):return []
    company=c.execute(select(entities).where(entities.c.id==company_id,entities.c.kind.in_(['legal_entity','trading_business','buying_account']))).mappings().first()
    if not company:return []
    base={k:'' for k in FIELDS}; ev={}
    def setfield(target,evidence,key,value,r):
        if value is not None and value!='' and r:
            target[key]=value;evidence[key]=provenance(c,r)
    base.update(canonical_company_id=company_id,company_name=company['label'],request_id=request_id,export_checked_at=now(),best_contact_channel='none')
    if company['kind']=='legal_entity':
        base['company_legal_name']=company['label']
        if (company['native_id'] or '').startswith('CRO:'):base['company_cro_number']=company['native_id'][4:]
    for pred,col,days in [('mail_domain','company_domain',60),('description','company_description',365),('company_profile','company_linkedin_url',60),('company_type','company_type',365),('business_address','company_business_address',365),('company_industry','company_industry',365)]:
        v,r=unique(accepted(c,company_id,pred,days=days))
        if pred=='mail_domain':
            from .email_intelligence import domains
            current_domains=domains(store,c,company_id)
            if len(current_domains)==1:
                v=next(iter(current_domains));r=c.execute(select(claims).where(claims.c.id==current_domains[v][0]['claim_id'])).mappings().one()
            else:v=None
        if pred=='company_profile':v=company_profile(v) if 'company_profile' in getattr(body,'target_fields',('company_profile',)) else None
        if isinstance(v,str):setfield(base,ev,col,v,r)
    a=assessment_for(store,c,company_id)
    base['company_qualification_status']=a['status'];base['company_qualification_reason']='; '.join(a['reasons'])
    q,r=unique(accepted(c,company_id,'qualification_evidence',days=730))
    if isinstance(q,dict):
        for col,k in [('company_turnover_eur','turnover_eur'),('company_financial_period_end','period_end'),('company_financial_scope','scope'),('company_employee_scope','employee_scope'),('company_employee_observed_on','headcount_date'),('company_employees_range_start','employees_min'),('company_employees_range_end','employees_max'),('company_industry','sector')]:
            setfield(base,ev,col,q.get(k),r)
    from .demand import fallback
    channel_cols={'switchboard':'company_phone_number','department_phone':'department_phone_number','general_email':'company_email_address','department_email':'department_email_address','contact_page':'company_contact_page_url'}
    requested=set(getattr(body,'target_fields',('role','profile','email','phone','company_channel','company_profile')))
    for ch in (fallback(store,c,company_id) if 'company_channel' in requested else []):
        col=channel_cols[ch['kind']]
        source_claim=c.execute(select(claims).where(claims.c.id==ch['evidence_id'])).mappings().first()
        if not source_claim or not claim_allowed(c,source_claim) or base[col]:continue
        if ch['kind'] in {'switchboard','department_phone'} and not fixed_line(ch['value']):continue
        base[col]=ch['value'];ev[col]=provenance(c,source_claim)
        if base['best_contact_channel']=='none':base['best_contact_channel']=ch['kind']
    people=reviewed_people(store,c,company_id,body.title_ids,body.match_mode,body.custom_titles,approved=True,limit=getattr(body,'contacts_per_company',2),only_person_id=person_id,department=getattr(body,'department',()),seniority=getattr(body,'seniority',()))
    from .email_intelligence import enabled,project
    enhanced=enabled() if enhanced is None else enhanced
    research={x['person_id']:x for x in project(store,c,company_id,body,include_mailbox=True,target_person_id=person_id)['people']} if enhanced and 'email' in requested else {}
    out=[]
    for person in people or [None]:
        row=base.copy(); evidence=ev.copy()
        if person:
            pid=person['person_id']
            if store.blocked(c,pid,company_id):continue
            role=c.execute(select(claims).where(claims.c.id==person['role_evidence'])).mappings().one()
            data=json.loads(role['value_json'])
            row.update(canonical_person_id=pid,contact_display_name=person['name'],contact_role_status='current_reviewed',contact_role_concept_id=person['match'].get('concept',''),contact_title_match_type=person['match']['match'],contact_role_checked_at=role['observed_at'])
            setfield(row,evidence,'contact_job_title',person['title'],role)
            for col,k in [('contact_first_name','first_name'),('contact_last_name','last_name'),('contact_location_country','country'),('contact_location_city','city'),('contact_industry','industry'),('contact_seniority','seniority')]:
                if isinstance(data.get(k),str):setfield(row,evidence,col,data[k],role)
            if 'profile' in requested and person['linkedin_url']:
                pr=c.execute(select(claims).where(claims.c.id==person['linkedin_evidence'][0])).mappings().one()
                setfield(row,evidence,'contact_linkedin_profile_url',person['linkedin_url'],pr);row['contact_profile_checked_at']=pr['observed_at']
                head=json.loads(pr['value_json']).get('headline')
                if isinstance(head,str):setfield(row,evidence,'contact_linkedin_headline',head,pr)
            if enhanced and 'email' in requested:
                findings=research.get(pid,{})
                candidates=findings.get('ranked_candidates',[])
                if candidates and candidates[0]['status']=='observed' and findings['final_enrichment_status'].startswith('OBSERVED_'):
                    top=candidates[0]
                    er=c.execute(select(claims).where(claims.c.id==top['evidence'][0]['claim_id'])).mappings().one()
                    setfield(row,evidence,'contact_email_address',top['email'],er)
                    row['contact_email_origin']=top['evidence'][0]['origin']
                    row['contact_email_address_status']='not_checked'
                    if row['company_domain']!=top['domain']:
                        d=c.execute(select(claims).where(claims.c.id==top['domain_evidence'][0]['claim_id'])).mappings().one()
                        setfield(row,evidence,'company_domain',top['domain'],d)
                    row['best_contact_channel']='direct_work_email'
                    if top.get('mailbox_assessment'):row.update(top['mailbox_assessment'])
            elif not enhanced and 'email' in requested:
                email,er=unique(accepted(c,pid,'professional_email_candidate',company_id))
                if isinstance(email,dict) and email.get('association_reviewed') is True and email.get('origin') in {'published','approved_provider'}:
                    from .domain_context import role_domains
                    address=named_email(email.get('email',''),row['company_domain']) if row['company_domain'] and row['company_domain'] in role_domains(store,c,company_id,pid) else None
                    if address:
                        setfield(row,evidence,'contact_email_address',address,er);row['contact_email_origin']=email['origin'];row['contact_email_address_status']='not_checked'
                        row['best_contact_channel']='direct_work_email'
                        mailbox=mailbox_assessment(c,er['id'])
                        if mailbox:row.update(mailbox)
            phone,pr=unique(accepted(c,pid,'professional_phone',company_id)) if 'phone' in requested else (None,None)
            if isinstance(phone,dict) and phone.get('owner')=='person' and phone.get('published') is True and phone.get('association_reviewed') is True:
                line=fixed_line(phone.get('value'))
                if line and line[0] not in {row['company_phone_number'],row['department_phone_number']}:
                    setfield(row,evidence,'contact_phone_number',line[0],pr);row['contact_phone_extension']=line[1];row['contact_phone_type']='office_extension' if line[1] else 'direct_work_line';row['contact_phone_status']='published_association_reviewed';row['contact_phone_evidence_id']=pr['id'];row['best_contact_channel']='direct_work_phone'
        if 'email' in requested and not row.get('contact_email_address'):
            # W1/A7: truthful origin when no address is exported.
            from .contact_status import classify
            channel=next((row[k] for k in ('department_email_address','company_email_address','department_phone_number','company_phone_number','company_contact_page_url') if row.get(k)),None)
            from .document_evidence import protected_email_seen
            # Also read legacy local observations collected before receipt tracking.
            hidden=protected_email_seen(c,company_id,request_id) or c.execute(select(claims.c.id).where(claims.c.subject_id==company_id,claims.c.predicate=='email_obfuscation').limit(1)).first() is not None
            origin=classify(channel=channel,obfuscated=hidden)
            row['contact_email_origin']=origin['address_origin']
            if origin['address_origin']=='unknown':row['contact_email_address_status']=origin['reason']
        row['field_evidence_refs']=json.dumps(evidence,ensure_ascii=False,sort_keys=True)
        out.append(row)
    return out

def mailbox_assessment(c,claim_id):
    """Only fresh, internally consistent external-business receipts qualify.

    The verifier's restricted append-only result table is authoritative,
    not a status copied from an export or a candidate. Never fall back to
    an older positive after a malformed newer external-business receipt.
    """
    from datetime import timedelta
    from .production_store import verification_results,utcnow,aware
    from .independent import PROVIDER
    moment=utcnow()
    rows=c.execute(select(verification_results).where(
        verification_results.c.candidate_claim==claim_id,
        verification_results.c.provider==PROVIDER,
        verification_results.c.expires_at>moment
    ).order_by(verification_results.c.checked_at.desc(),verification_results.c.id.desc()).limit(100)).mappings()
    for r in rows:
        try:
            v=json.loads(r['result'])
            if not isinstance(v,dict):return None
            if v.get('mode')!='external_approved_business':continue
            checked=aware(r['checked_at']);expiry=aware(r['expires_at'])
            reported=datetime.fromisoformat(v['checked_at']);reported_expiry=datetime.fromisoformat(v['expires_at'])
            if (v.get('independent') is not True or
                not re.fullmatch(r'[a-f0-9]{64}',v.get('response_sha256','')) or
                not reported.tzinfo or not reported_expiry.tzinfo or
                not timedelta(0)<=moment-checked<=timedelta(days=30) or
                not timedelta(0)<=moment-reported<=timedelta(days=30) or
                abs(checked-reported)>timedelta(minutes=1) or
                not moment<min(expiry,reported_expiry) or
                expiry>checked+timedelta(days=30) or
                reported_expiry>reported+timedelta(days=30,seconds=1)):
                return None
            status={'provider_reports_valid':'deliverable','provider_reports_invalid':'undeliverable','catch_all_unknown_mailbox':'catch_all_unknown','do_not_use':'do_not_use','unknown':'unknown'}.get(v.get('mailbox'),'unknown')
            if status=='deliverable' and (v.get('catch_all')!='no' or v.get('provider_status')!='valid'):status='unknown'
            return {'contact_email_address_status':status,'contact_mailbox_provider':r['provider'],'contact_mailbox_checked_at':checked.isoformat(),'contact_email_catch_all':v.get('catch_all','unknown')}
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return None
    return None


def csv_cell(v):
    if v is None:return ''
    s=str(v)
    # Excel-safe default; original text retained in canonical graph.
    if s.lstrip().startswith(('=','+','-','@')) or s.startswith(('\t','\r','\n')):return "'"+s
    return s

def render_csv(rows):
    buf=io.StringIO(newline='');w=csv.DictWriter(buf,fieldnames=FIELDS,lineterminator='\r\n',extrasaction='ignore')
    w.writeheader()
    for r in rows:w.writerow({k:csv_cell(r.get(k,'')) for k in FIELDS})
    return buf.getvalue()


def has_individual_route(row):
    """Filter reviewed projections only. A published address is not proof of delivery."""
    from .email_patterns import business_email
    if not (row.get('canonical_person_id') and row.get('contact_display_name')
            and row.get('contact_job_title') and row.get('contact_role_status') == 'current_reviewed'):
        return False
    if linkedin_reference(row.get('contact_linkedin_profile_url')):
        return True
    if (row.get('contact_phone_status') == 'published_association_reviewed'
            and fixed_line(row.get('contact_phone_number'))):
        return True
    return bool(row.get('contact_email_origin') in {'published', 'approved_provider'}
                and row.get('contact_email_address_status') not in {'undeliverable', 'do_not_use'}
                and business_email(row.get('contact_email_address'), row.get('company_domain')))
