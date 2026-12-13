"""Private post-freeze adjudication. Never imported by discovery.

The independent reviewer supplies decisions after inspecting actual sources.
This command also checks the frozen row against an isolated, trusted copy of
the application and verification ledgers. A prediction or a vendor label
alone cannot authorize positive acceptance credit. No network calls.
"""
import csv,hashlib,json,re
from datetime import datetime,timezone,timedelta
from urllib.parse import urlsplit
from sqlalchemy import select,text
from .contact_benchmark import ORIGINAL,compare,sha,read_json,evaluate,write_private,norm,wilson
from .contact_export import project_company,mailbox_assessment,fixed_line
from .demand import requests,results,LeadRequest
from .production_store import verification_results,aware
from .independent import PROVIDER
from .store import claims

REFERENCE_SHA='d14edc3abc2cbeb80b311fc0f998a7b06cb525cc5cae8ee00752d84314e4cb18'
GATES={'identity':29,'title':29,'profile':29,'joint':29,'email':27,'mailbox':24,'phone':10,'fallback':29}
REVIEW_FIELDS={'identity','title','profile','profile_page','email','mailbox','phone','fallback'} | {'field:'+k for k in ORIGINAL}
INPUT_FIELDS={'company_name','company_domain'}
SEMANTIC_FIELDS={'company_description','company_employees_range_start','company_employees_range_end','company_industry','contact_industry'}
FALLBACK_FIELDS=('company_phone_number','department_phone_number','company_email_address','department_email_address','company_contact_page_url')
IDENTITY=('contact_first_name','contact_last_name')
# Owner decision C16(b), 2026-12-13: R07 "profile" credit is either the
# historical LinkedIn URL, or a person-level professional page published by the
# company itself on its own domain (the evidence page for the exported name and
# title), confirmed by the same independent reviewer ('profile_page'). GATES
# thresholds are unchanged; the two bases are reported separately.
PROFILE_DEFINITION='linkedin_match_or_reviewed_company_published_person_page'
def company_person_page(top,current):
    """The exported title's evidence page is on the company's own domain and
    unchanged in the trusted ledger. A third-party or aggregator page never counts."""
    try:url=json.loads(top['field_evidence_refs'])['contact_job_title']['url']
    except (ValueError,TypeError,KeyError):return False
    domain=(top.get('company_domain') or '').lower().removeprefix('www.')
    host=(urlsplit(url).hostname or '').lower().removeprefix('www.')
    return bool(domain) and urlsplit(url).scheme=='https' and (host==domain or host.endswith('.'+domain)) and matching_field(top,current,'contact_job_title')

def digest(row):
    return hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def validate_reviews(review,prediction_sha,reference_sha):
    if set(review)!={'predictions_sha256','reference_sha256','reviewer','reviewed_at','items'} or review['predictions_sha256']!=prediction_sha or review['reference_sha256']!=reference_sha:raise ValueError('Adjudication identity mismatch')
    if not isinstance(review['reviewer'],str) or not 1<=len(review['reviewer'].strip())<=200:raise ValueError('Independent reviewer required')
    stamp=datetime.fromisoformat(review['reviewed_at'])
    if stamp.tzinfo is None or not timedelta(0)<=datetime.now(timezone.utc)-stamp<=timedelta(days=30):raise ValueError('Adjudication timestamp invalid')
    out={}
    if not isinstance(review['items'],list) or len(review['items'])>100:raise ValueError('Review cohort limit')
    for item in review['items']:
        if set(item)!={'id','row_sha256','decisions'} or item['id'] in out or not re.fullmatch(r'[a-f0-9]{64}',item['row_sha256']):raise ValueError('Invalid review identity')
        decisions=item['decisions']
        if not isinstance(decisions,dict) or not set(decisions)<=REVIEW_FIELDS:raise ValueError('Unexpected review field')
        for d in decisions.values():
            if not isinstance(d,dict) or set(d)!={'status','evidence_refs'} or d['status'] not in {'correct','incorrect','unknown'} or not isinstance(d['evidence_refs'],list) or len(d['evidence_refs'])>10:raise ValueError('Invalid review decision')
            # These references are reviewer-supplied evidence, not fetched or
            # assumed true by the program. Positive/negative decisions must
            # record inspectable independent evidence or a provider receipt.
            if d['status']!='unknown' and not d['evidence_refs']:raise ValueError('Adjudicated decision needs evidence')
            for ref in d['evidence_refs']:
                if not isinstance(ref,str) or not 1<=len(ref)<=500:raise ValueError('Invalid evidence reference')
                p=urlsplit(ref)
                if p.scheme=='https' and p.hostname and not p.username and not p.password:continue
                if re.fullmatch(r'receipt:[a-zA-Z0-9:_-]{1,100}',ref):continue
                raise ValueError('Evidence must reference a public source or private receipt')
        out[item['id']]=item
    return out,stamp

def live_row(store,c,pred,top):
    rid=pred.get('request_id')
    if not rid or top.get('request_id')!=rid:return None
    record=c.execute(select(requests).where(requests.c.id==rid,requests.c.state=='completed')).mappings().first()
    if not record:return None
    body=LeadRequest.model_validate_json(record['request_json'])
    company=top.get('canonical_company_id')
    if company not in body.account_ids or not c.execute(select(results.c.entity_id).where(results.c.request_id==rid,results.c.entity_id==company)).first():return None
    fresh=project_company(store,c,company,body,rid)
    matched=[r for r in fresh if r['canonical_person_id']==top.get('canonical_person_id')]
    return matched[0] if len(matched)==1 else None

def matching_field(top,current,k):
    if not compare(k,top.get(k),current.get(k)):return False
    try:
        a=json.loads(top['field_evidence_refs'])[k];b=json.loads(current['field_evidence_refs'])[k]
        return a==b and bool(a['claim_id'] and a['url'] and a['locator'])
    except (ValueError,TypeError,KeyError):return False

def provider_receipt(c,top,current,decision,*,positive=True):
    if not matching_field(top,current,'contact_email_address'):return False
    if positive and (current.get('contact_email_address_status')!='deliverable' or current.get('contact_email_catch_all')!='no'):return False
    if not positive and current.get('contact_email_address_status') not in {'deliverable','undeliverable','catch_all_unknown','do_not_use'}:return False
    if any(top.get(k)!=current.get(k) for k in ('contact_email_address_status','contact_email_catch_all','contact_mailbox_provider','contact_mailbox_checked_at')):return False
    claim=json.loads(current['field_evidence_refs'])['contact_email_address']['claim_id']
    assessment=mailbox_assessment(c,claim)
    if not assessment or any(current.get(k)!=v for k,v in assessment.items()):return False
    for receipt in c.execute(select(verification_results).where(verification_results.c.candidate_claim==claim,verification_results.c.provider==PROVIDER)).mappings():
        if aware(receipt['checked_at']).isoformat()!=current['contact_mailbox_checked_at']:continue
        if 'receipt:'+receipt['id'] not in decision['evidence_refs']:continue
        request=c.execute(text('SELECT candidate_claim,provider,state,result_json FROM verification_requests WHERE id=:id'),{'id':receipt['id']}).mappings().first()
        if request and request['candidate_claim']==claim and request['provider']==PROVIDER and request['state']=='completed' and json.loads(request['result_json'])==json.loads(receipt['result']):return True
    return False

def adjudicate(store,prediction_path,freeze_path,label_path,review_path,reference_path):
    # Reuse the existing freeze and historical evaluation checks.
    historical=evaluate(prediction_path,freeze_path,label_path)
    pred=read_json(prediction_path);labels=read_json(label_path)
    # Verify the original raw CSV itself rather than trusting a SHA string
    # asserted in a mutable derived labels file.
    reference_sha=sha(reference_path)
    if reference_sha!=labels['reference_sha256']:raise ValueError('Reference file hash mismatch')
    with open(reference_path,encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        if reader.fieldnames!=ORIGINAL:raise ValueError('Reference header mismatch')
        originals=list(reader)
    expected=[{'id':hashlib.sha256((reference_sha+':'+str(i)).encode()).hexdigest()[:24],'reference':r} for i,r in enumerate(originals)]
    if labels['items']!=expected:raise ValueError('Derived labels do not match raw reference')
    review=read_json(review_path);reviews,stamp=validate_reviews(review,sha(prediction_path),reference_sha)
    frozen=datetime.fromisoformat(read_json(freeze_path)['frozen_at'])
    if frozen.tzinfo is None or stamp<frozen:raise ValueError('Review must follow prediction freeze')
    label_ids={x['id'] for x in labels['items']}
    if len(label_ids)!=len(labels['items']) or set(reviews)-label_ids:raise ValueError('Unexpected review target')
    mapping={x['id']:x for x in pred['predictions']}
    if set(mapping)-label_ids:raise ValueError('Unexpected prediction target')
    profile_basis={'linkedin':0,'company_page':0}
    counts=dict.fromkeys(GATES,0);returned=0;unknown=0;failures=0;live_count=0;live_requests=set();joint_email=0
    fields={k:{'denominator':v['denominator'],'target':v['target_60pct'],'historical_exact':v['top1_exact'],'correct':0,'returned':v['returned_top1'],'discovery_credit_eligible':k not in INPUT_FIELDS} for k,v in historical['fields'].items()}
    judged={k:{'correct':0,'incorrect':0,'unknown':0} for k in REVIEW_FIELDS}
    for label in labels['items']:
        ref=label['reference'];p=mapping.get(label['id'],{});top=(p.get('rows') or [{}])[0]
        if top.get('canonical_person_id'):returned+=1
        if p.get('state','').startswith('failed'):failures+=1
        r=reviews.get(label['id'])
        if r and r['row_sha256']!=digest(top):raise ValueError('Reviewed row changed')
        decisions=r['decisions'] if r else {}
        for k in REVIEW_FIELDS:judged[k][decisions.get(k,{}).get('status','unknown')]+=1
        if not r or not top:unknown+=1;continue
        # The independent reviewer must establish current truth; the
        # canonical database then independently constrains what the engine
        # actually returned, including revocation and expiry.
        with store.engine.connect() as c:
            current=live_row(store,c,p,top)
            if current is None:unknown+=1;continue
            # Never grant real-run credit from a self-reported prediction flag.
            if pred.get('mode')=='actual_api':
                from .contact_queue import state as research_state
                rid=p.get('request_id')
                observed=research_state(store,rid)
                if rid in live_requests or not observed.get('live_discovery') or not observed.get('receipts') or observed.get('state') not in {'completed','partial'}:
                    unknown+=1;continue
                live_requests.add(rid);live_count+=1
            def ok(k):return decisions.get(k,{}).get('status')=='correct'
            def historical_match(k):return compare(k,top.get(k),ref[k]) and matching_field(top,current,k)
            company=compare('company_domain',top.get('company_domain'),ref['company_domain']) and matching_field(top,current,'company_domain')
            identity=company and ok('identity') and all(historical_match(k) for k in IDENTITY)
            title=identity and ok('title') and historical_match('contact_job_title')
            linkedin=identity and ok('profile') and historical_match('contact_linkedin_profile_url')
            company_page=identity and not linkedin and ok('profile_page') and company_person_page(top,current)
            profile=linkedin or company_page
            profile_basis['linkedin']+=bool(linkedin);profile_basis['company_page']+=bool(company_page)
            email=identity and ok('email') and historical_match('contact_email_address')
            counts['identity']+=bool(identity);counts['title']+=bool(title);counts['profile']+=bool(profile);counts['joint']+=bool(title and profile);counts['email']+=bool(email)
            joint_email+=bool(title and profile and email)
            for k,metric in fields.items():
                if not norm(ref[k]):continue
                decision='field:'+k
                if k=='company_name':valid=company and ok(decision) and compare(k,top.get(k),current.get(k)) and compare(k,top.get(k),ref[k])
                elif k=='company_domain':valid=company and ok(decision)
                elif k in IDENTITY:valid=identity
                elif k=='contact_job_title':valid=title
                elif k=='contact_linkedin_profile_url':valid=profile
                elif k=='contact_email_address':valid=email
                elif k=='contact_email_address_status':valid=email and ok(decision) and provider_receipt(c,top,current,decisions[decision],positive=False)
                else:
                    valid=(identity if k.startswith('contact_') else company) and ok(decision) and matching_field(top,current,k)
                    if k not in SEMANTIC_FIELDS:valid=valid and compare(k,top.get(k),ref[k])
                metric['correct']+=bool(valid)
            if email and ref['contact_email_address_status']=='deliverable' and ok('mailbox') and provider_receipt(c,top,current,decisions['mailbox']):counts['mailbox']+=1
            if identity and ok('phone') and fixed_line(top.get('contact_phone_number','')) and matching_field(top,current,'contact_phone_number') and current.get('contact_phone_status')=='published_association_reviewed':counts['phone']+=1
            if company and ok('fallback') and any(matching_field(top,current,k) for k in FALLBACK_FIELDS):counts['fallback']+=1
    original=labels['reference_sha256']==REFERENCE_SHA and historical['rows']==47
    # Controlled or incomplete acquisition never passes the original gate.
    actual=pred.get('mode')=='actual_api' and live_count>0
    for metric in fields.values():
        n=metric['denominator'];k=metric['correct'];returned_fields=metric['returned']
        metric.update(recall=k/n if n else None,precision=k/returned_fields if returned_fields else None,coverage=returned_fields/n if n else None,ci95=wilson(k,n))
    field_gate=all(v['target'] is None or v['correct']>=v['target'] for v in fields.values())
    passed=bool(original and actual and len(mapping)==47 and field_gate and all(counts[k]>=v for k,v in GATES.items()))
    return {'mode':'independent_reviewer_and_trusted_ledger_adjudication','reference_sha256':labels['reference_sha256'],'predictions_sha256':sha(prediction_path),'review_sha256':sha(review_path),'rows':historical['rows'],'counts':counts,'thresholds':GATES,'profile_definition':PROFILE_DEFINITION,'profile_basis':profile_basis,'field_metrics':fields,'field_gate_pass':field_gate,'joint_email_top1':joint_email,'joint_email_proposed_target':27,'trusted_live_rows':live_count,'decisions':judged,'returned_named_rows':returned,'unadjudicated_or_unavailable_rows':unknown,'failed_accounts':failures,'original_reference':original,'live_acquisition_evidence':actual,'benchmark_pass':passed,'limitations':['Reviewer independence and source correctness are external prerequisites; this command validates evidence linkage and current canonical state, not the reviewer identity.','Run only against a trusted isolated database snapshot with verification ledger read access. No prediction-only provider credit.']}

def main():
    import argparse,os
    from .store import Store
    p=argparse.ArgumentParser(description='Private post-freeze adjudication against an isolated trusted ledger')
    p.add_argument('predictions');p.add_argument('freeze');p.add_argument('labels');p.add_argument('review');p.add_argument('reference');p.add_argument('report')
    p.add_argument('--confirm-isolated-reviewed-ledger',action='store_true')
    a=p.parse_args()
    if not a.confirm_isolated_reviewed_ledger:raise PermissionError('Explicit isolated reviewer context required')
    store=Store(os.environ['KW_ADJUDICATION_DATABASE_URL'],create_schema=False)
    try:write_private(a.report,adjudicate(store,a.predictions,a.freeze,a.labels,a.review,a.reference))
    finally:store.engine.dispose()
if __name__=='__main__':main()
