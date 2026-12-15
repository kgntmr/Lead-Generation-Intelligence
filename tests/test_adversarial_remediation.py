"""Regression reproductions from audit A04/A08/A09/A11/A13/A15/A16/A19/A22/A26.

These use synthetic records and real local persistence. No provider credential,
benchmark reference label, professional record or external request is used.
"""
import csv,json,time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch
import httpx,pytest
from sqlalchemy import select,update,text
from fastapi.testclient import TestClient
from lead_engine.store import Store,claims,sources
from lead_engine.demand import LeadRequest,submit,step,fallback
from lead_engine.professional import fresh
from lead_engine.titles import match_title
from lead_engine.contact_benchmark import ORIGINAL,prepare,run,freeze,evaluate,write_private,sha,read_json
from lead_engine.contact_queue import run_request,state
from lead_engine.contact_export import project_company
from test_contact_v05 import fixture,source_html

def test_a04_exact_freshness_boundary():
    from lead_engine import professional
    stamp=datetime(2026,1,1,tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return stamp
    row={'status':'accepted','valid_from':None,'valid_to':None,'origin_status':'observed'}
    with patch.object(professional,'datetime',Clock):
        assert fresh({**row,'observed_at':(stamp-timedelta(days=60)).isoformat()})
        assert not fresh({**row,'observed_at':(stamp-timedelta(days=60,seconds=1)).isoformat()})
        assert not fresh({**row,'observed_at':(stamp+timedelta(seconds=1)).isoformat()})

def test_a08_compound_title_controls():
    assert match_title('CFO and Finance Director',['finance.cfo'])['compound']
    assert match_title('Chief Financial Officer / Operations Director',['ops.director'])['compound']
    assert not match_title('Former CFO and Finance Director',['finance.cfo'])
    assert not match_title('Assistant CFO and Finance Director',['finance.cfo'])
    assert not match_title('CFO and unrelated phrase',['finance.cfo'])
    assert not match_title('CFO and Finance Director',['finance.cfo'],'exact')

def test_a09_typed_request_selection(prod_store,seeded):
    assert set(('department','seniority','location','company_size','target_fields','free_only'))<=set(LeadRequest.model_fields)
    body=LeadRequest(request_key='typed-criteria',count=1,department=['finance'],seniority=['c_suite'],company_size=(20,100),target_fields=['role'],contacts_per_company=1)
    assert body.free_only and body.location=='IE'
    for changes in ({'company_size':(1,100)},{'free_only':False},{'target_fields':['email']},{'location':'US'},{'contacts_per_company':4}):
        with pytest.raises(ValueError):LeadRequest.model_validate({**body.model_dump(),**changes})

def test_a11_signed_command_one_use_after_restart(prod_store,seeded):
    from lead_engine.contact_worker_api import create_app
    from lead_engine.wake import signature
    company,ident,_,_=fixture(prod_store,seeded)
    secret='a'*40;stamp=int(time.time());nonce='c'*32
    headers={'X-KW-Wake-Timestamp':str(stamp),'X-KW-Wake-Command':nonce,'X-KW-Wake-Signature':signature(secret,'run',ident,stamp,nonce)}
    with TestClient(create_app(prod_store,secret,lambda *_:(source_html(),{}))) as c:
        assert c.post('/internal/run',headers=headers,json={'request_id':ident}).status_code==202
        assert c.post('/internal/run',headers=headers,json={'request_id':ident}).status_code==403
    url=str(prod_store.engine.url)
    reopened=Store(url,create_schema=False)
    with TestClient(create_app(reopened,secret,lambda *_:pytest.fail('Replayed command')) ) as c:
        assert c.post('/internal/run',headers=headers,json={'request_id':ident}).status_code==403
    reopened.engine.dispose()

def test_a13_expired_assessment_new_attempt_retains_receipt(tmp_path,monkeypatch):
    from alembic import command
    from alembic.config import Config
    from lead_engine import independent
    url='sqlite:///'+str(tmp_path/'verifier.db')
    monkeypatch.setenv('KW_DATABASE_URL',url);command.upgrade(Config('alembic.ini'),'head')
    s=Store(url,create_schema=False)
    with s.engine.begin() as c:
        s.source(c,'verify-remediation','Synthetic','https://example.org',True)
        snap=s.snapshot(c,'verify-remediation','a'*64)
        co=s.entity(c,'legal_entity','verify:co','Synthetic Company')
        person=s.entity(c,'person','verify:p','Synthetic Person')
        s.claim(c,person,'works_at',{},snap,'role',object_id=co,status='accepted')
        s.claim(c,co,'mail_domain','example.org',snap,'domain',status='accepted')
        claim=s.claim(c,person,'professional_email_candidate',{'email':'test@example.org'},snap,'email',object_id=co,status='accepted')
    approval=independent.Approval('v1','synthetic','test-dpa',(datetime.now(timezone.utc)+timedelta(days=60)).isoformat(),3,3,1,True,True,('test@example.org',))
    called=[]
    def provider(address,key):
        called.append(address)
        return {'address':address,'status':'valid','catchall_domain':False}
    result=independent.verify_once(s,claim,approval,transport=provider)
    assert independent.verify_once(s,claim,approval,transport=provider)==result
    assert len(called)==1
    # Retain the immutable provider response and age the validity metadata.
    expired=datetime.now(timezone.utc)-timedelta(seconds=1)
    with s.engine.begin() as c:
        c.execute(text('UPDATE verification_results SET checked_at=:y,expires_at=:x'),{'x':expired,'y':expired-timedelta(days=30)})
    new=independent.verify_once(s,claim,approval,transport=provider)
    assert new['response_sha256']==result['response_sha256'] and len(called)==2
    assert datetime.fromisoformat(new['expires_at'])>datetime.fromisoformat(result['expires_at'])
    assert independent.verify_once(s,claim,approval,transport=provider)==new and len(called)==2
    with s.engine.connect() as c:
        assert c.execute(text('SELECT COUNT(*) FROM verification_requests')).scalar_one()==2
        assert c.execute(text('SELECT COUNT(*) FROM verification_results')).scalar_one()==2
        assert c.execute(text('SELECT SUM(reserved_cents) FROM verification_requests')).scalar_one()==2
    s.engine.dispose()

def make_benchmark(tmp_path):
    ref=tmp_path/'reference.csv';inp=tmp_path/'inputs.json';labels=tmp_path/'labels.json';res=tmp_path/'resolution.json'
    row={k:'' for k in ORIGINAL}
    row.update(company_name='Synthetic Company',company_domain='example.org',contact_first_name='Synthetic',contact_last_name='Contact',contact_job_title='CFO',contact_linkedin_profile_url='https://www.linkedin.com/in/synthetic-contact',contact_email_address='synthetic@example.org',contact_email_address_status='deliverable')
    with ref.open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=ORIGINAL);writer.writeheader()
        for domain in ('example.org','example.net','example.com'):writer.writerow({**row,'company_domain':domain})
    prepare(ref,inp,labels)
    ids=[x['id'] for x in read_json(inp)['items']]
    write_private(res,{'input_sha256':sha(inp),'account_ids':{i:'legal_entity:'+str(n+1)*32 for n,i in enumerate(ids)}})
    return ref,inp,labels,res,ids,row

def test_a15_failure_middle_account_preserves_cohort(tmp_path,monkeypatch):
    ref,inp,labels,res,ids,row=make_benchmark(tmp_path)
    monkeypatch.setenv('KW_BENCHMARK_COOKIE','synthetic');monkeypatch.setenv('KW_BENCHMARK_CSRF','synthetic')
    class Client:
        def __init__(self,*args,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def post(self,path,**kwargs):
            if path=='/v1/lead-requests':
                account=kwargs['json']['account_ids'][0]
                if account.endswith('2'*32):return httpx.Response(500,request=httpx.Request('POST','https://example.org'))
                payload={'id':'lead_request:'+account[-32:]}
            else:payload={'state':'completed','research':{'state':'completed','live_discovery':False}}
            return httpx.Response(200,json=payload,request=httpx.Request('POST','https://example.org'))
        def get(self,path):
            return httpx.Response(200,json={'items':[]},request=httpx.Request('GET','https://example.org'))
    with patch.object(httpx,'Client',Client):
        result=run(inp,res,tmp_path/'results.json','synthetic')
    assert result['rows']==3 and result['failed_accounts']==1
    output=read_json(tmp_path/'results.json')['predictions']
    assert [r['id'] for r in output]==ids
    assert [r['state'] for r in output]==['completed','failed_api','completed']
    assert output[1]['retries']==2
    assert len(list((tmp_path/'results.json.checkpoints').glob('*.json')))==4

def test_a16_a19_no_unadjudicated_receipt_credit(tmp_path):
    ref,inp,labels,res,ids,row=make_benchmark(tmp_path)
    fake={**row,'contact_email_catch_all':'no','contact_mailbox_provider':'fake','contact_mailbox_checked_at':'not-a-timestamp','contact_phone_number':'invalid','contact_phone_status':'published_association_reviewed','company_phone_number':'invalid'}
    p=tmp_path/'pred.json';f=tmp_path/'freeze.json'
    write_private(p,{'input_sha256':sha(inp),'reference_sha256':sha(ref),'commit':'synthetic','mode':'contract','predictions':[{'id':ids[0],'rows':[fake]}]})
    freeze(p,f);r=evaluate(p,f,labels)
    assert r['rows']==3 and len(r['fields'])==20
    assert not r['fields']['company_name']['discovery_credit_eligible']
    assert not r['fields']['company_domain']['discovery_credit_eligible']
    assert r['provider_reported_positive_exact']==r['direct_phone_rows']==r['fallback_rows']==0
    assert r['independent_contact_assessment_status']=='NOT_ADJUDICATED'
    assert r['benchmark_pass'] is False

def test_a22_graph_fallback_source_revocation(prod_store,seeded):
    with prod_store.engine.begin() as c:
        prod_store.claim(c,seeded['a'],'business_channel',{'owner':'company','published':True,'kind':'general_email','value':'info@example.org'},seeded['snap'],'company contact',status='accepted')
        assert len(fallback(prod_store,c,seeded['a']))==1
        c.execute(update(sources).where(sources.c.id=='fixture').values(approved_local=0))
        assert not fallback(prod_store,c,seeded['a'])

def test_a26_watch_scope_and_output_field_selection(prod_store,seeded):
    from lead_engine.watchlists import create,check_now
    from lead_engine.demand import requests
    from lead_engine.contact_review import accept
    company,ident,policy,body=fixture(prod_store,seeded)
    run_request(prod_store,ident,fetcher=lambda *_:(source_html(),{}))
    with prod_store.engine.connect() as c:
        pending=list(c.execute(select(claims).where(claims.c.object_id==company,claims.c.status=='pending')).mappings())
    for field in ('works_at','professional_profile','professional_email_candidate','professional_phone'):
        accept(prod_store,next(x['id'] for x in pending if x['predicate']==field),'synthetic')
    with prod_store.engine.connect() as c:
        row=project_company(prod_store,c,company,body,ident)[0];pid=row['canonical_person_id']
        assert row['contact_email_address']
        scoped=LeadRequest.model_validate({**body.model_dump(),'person_id':pid,'target_fields':['role']})
        row=project_company(prod_store,c,company,scoped,ident)[0]
        assert row['canonical_person_id']==pid and not row['contact_email_address'] and not row['contact_phone_number'] and not row['contact_linkedin_profile_url']
    watch=create(prod_store,'synthetic-owner',ident,[company],pid)
    rid=check_now(prod_store,'synthetic-owner',watch,'check-synthetic')
    with prod_store.engine.connect() as c:
        saved=LeadRequest.model_validate_json(c.execute(select(requests.c.request_json).where(requests.c.id==rid)).scalar_one())
        assert saved.person_id==pid and saved.account_ids==[company]

def test_aud015_stage_failure_durable(prod_store,seeded,monkeypatch):
    from lead_engine import email_intelligence
    company,ident,_,_=fixture(prod_store,seeded)
    def fail(*a,**kw):raise RuntimeError('synthetic stage failure')
    monkeypatch.setattr(email_intelligence,'refresh_request',fail)
    r=run_request(prod_store,ident,fetcher=lambda *_:(source_html(),{}))
    assert r['state']=='partial' and r['stage_errors']['email_enrichment']=='RuntimeError'
    assert state(prod_store,ident)['stage_errors']['email_enrichment']=='RuntimeError'
    s=Store(str(prod_store.engine.url),create_schema=False)
    assert state(s,ident)['state']=='partial';s.engine.dispose()

def test_mcp_auth_and_shared_request_services(prod_store,seeded,auth,monkeypatch):
    from lead_engine.api import create_app
    monkeypatch.setenv('KW_MCP_ENABLED','1')
    app=create_app(prod_store,issuer=auth['issuer'],audience=auth['audience'],public_key=auth['public_key'],contact_reader=prod_store)
    with TestClient(app) as c:
        def call(method,params=None,role='owner',sub='synthetic-operator',origin=None):
            h={'Authorization':'Bearer '+auth['token'](role,sub=sub)}
            if origin:h['Origin']=origin
            return c.post('/mcp',headers=h,json={'jsonrpc':'2.0','id':1,'method':method,'params':params or {}})
        assert c.post('/mcp',json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).status_code==401
        assert call('tools/list',role='researcher').status_code==403
        assert call('tools/list',origin='https://unrelated.example.org').status_code==403
        assert call('initialize',{'protocolVersion':'2025-11-25'}).json()['result']['protocolVersion']=='2025-11-25'
        assert {tool['name'] for tool in call('tools/list').json()['result']['tools']} == {
            'list_lead_requests','generate_leads','advance_leads','lead_status',
            'reviewed_contacts','start_research','cancel_research','list_titles'}
        r=call('tools/call',{'name':'generate_leads','arguments':{'request_key':'mcp-test-001','count':1}})
        assert not r.json()['result']['isError']
        data=json.loads(r.json()['result']['content'][0]['text']);ident=data['id']
        assert c.get('/v1/lead-requests/'+ident,headers={'Authorization':'Bearer '+auth['token']('owner')}).status_code==200
        other=call('tools/call',{'name':'lead_status','arguments':{'request_id':ident}},sub='other-owner')
        assert other.json()['result']['isError']
        bad=call('tools/call',{'name':'generate_leads','arguments':{'request_key':'mcp-test-002','count':101}})
        assert bad.json()['error']['code']==-32602


def test_mailbox_receipt_integrity_and_exact_expiry(prod_store,seeded):
    from lead_engine.contact_export import mailbox_assessment
    from lead_engine.production_store import verification_results,utcnow
    from lead_engine.independent import PROVIDER
    moment=utcnow()
    with prod_store.engine.begin() as c:
        company=seeded['a']
        pid=prod_store.entity(c,'person','receipt-test:person','Synthetic Person')
        cl=prod_store.claim(c,pid,'professional_email_candidate',{'email':'synthetic@example.org'},seeded['snap'],'synthetic',object_id=company,status='accepted')
        def receipt(ident,checked,expiry,**changes):
            value={'mailbox':'provider_reports_valid','catch_all':'no','provider_status':'valid','mode':'external_approved_business','independent':True,'checked_at':checked.isoformat(),'expires_at':expiry.isoformat(),'response_sha256':'a'*64,**changes}
            c.execute(verification_results.insert().values(id=ident,candidate_claim=cl,provider=PROVIDER,result=json.dumps(value),checked_at=checked,expires_at=expiry))
        checked=moment-timedelta(minutes=2);expiry=checked+timedelta(days=30)
        receipt('receipt-old-valid',checked,expiry)
        assert mailbox_assessment(c,cl)['contact_email_address_status']=='deliverable'
        receipt('receipt-malformed',moment-timedelta(minutes=1),moment+timedelta(days=29),response_sha256='fabricated')
        assert mailbox_assessment(c,cl) is None
        c.execute(verification_results.delete().where(verification_results.c.id=='receipt-malformed'))
        receipt('receipt-future',moment+timedelta(hours=1),moment+timedelta(days=30))
        assert mailbox_assessment(c,cl) is None
        c.execute(verification_results.delete().where(verification_results.c.id=='receipt-future'))
        c.execute(verification_results.update().where(verification_results.c.id=='receipt-old-valid').values(expires_at=moment-timedelta(seconds=1)))
        assert mailbox_assessment(c,cl) is None

def test_watch_cancel_delete_and_scope_race(prod_store,seeded):
    from lead_engine.watchlists import create,stop,remove,check_now,list_watches
    from lead_engine.contact_queue import cancel,request_wake
    company,ident,_,body=fixture(prod_store,seeded)
    watch=create(prod_store,'synthetic-owner',ident,[company])
    with pytest.raises(KeyError):stop(prod_store,'other-owner',watch)
    with pytest.raises(PermissionError):remove(prod_store,'synthetic-owner',watch)
    rid=check_now(prod_store,'synthetic-owner',watch,'check-first-001')
    with pytest.raises(PermissionError):check_now(prod_store,'synthetic-owner',watch,'check-overlap-001')
    assert stop(prod_store,'synthetic-owner',watch)==rid
    with pytest.raises(PermissionError):check_now(prod_store,'synthetic-owner',watch,'check-second-001')
    with pytest.raises(PermissionError):request_wake(prod_store,'synthetic-owner',ident,watch_id=watch)
    with pytest.raises(PermissionError):remove(prod_store,'synthetic-owner',watch)
    cancel(prod_store,rid)
    remove(prod_store,'synthetic-owner',watch)
    assert not list_watches(prod_store,'synthetic-owner')

def test_email_evaluation_no_self_reported_mailbox_credit():
    from lead_engine.email_evaluation import evaluate
    address='synthetic@example.org'
    pred={'cohort':'synthetic','mode':'live_acquisition','items':[{'id':'one','ranked_candidates':[{'email':address,'status':'observed','mailbox_verification':'deliverable','mailbox_assessment':{'contact_mailbox_provider':'fake','contact_mailbox_checked_at':'not-a-timestamp','contact_email_catch_all':'no'}}]}]}
    truth={'cohort':'synthetic','items':[{'id':'one','independently_established_current_emails':[address]}]}
    r=evaluate(pred,truth)
    assert r['counts']['top1_correct']==1
    assert r['counts']['independent_mailbox_positive']==0


def test_private_adjudication_checks_actual_current_evidence(prod_store,seeded,tmp_path):
    from lead_engine.benchmark_adjudication import adjudicate,digest
    from lead_engine.contact_review import accept
    from lead_engine.production_store import source_policies,utcnow
    company,ident,policy,body=fixture(prod_store,seeded)
    run_request(prod_store,ident,fetcher=lambda *_:(source_html(),{}))
    with prod_store.engine.connect() as c:
        pending=list(c.execute(select(claims).where(claims.c.object_id==company,claims.c.status=='pending')).mappings())
    for pred in ('works_at','professional_profile','professional_email_candidate','professional_phone'):
        accept(prod_store,next(x['id'] for x in pending if x['predicate']==pred),'synthetic-reviewer')
    with prod_store.engine.connect() as c:
        row=project_company(prod_store,c,company,body,ident)[0]
    reference=tmp_path/'reference.csv';inp=tmp_path/'input.json';labels=tmp_path/'labels.json'
    with reference.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=ORIGINAL);w.writeheader()
        w.writerow({k:row[k] for k in ORIGINAL})
    prepare(reference,inp,labels)
    target=read_json(inp)['items'][0]['id'];p=tmp_path/'pred.json';fr=tmp_path/'freeze.json'
    write_private(p,{'input_sha256':sha(inp),'reference_sha256':sha(reference),'commit':'synthetic','mode':'contract','predictions':[{'id':target,'request_id':ident,'state':'completed','rows':[row]}]})
    freeze(p,fr)
    review=tmp_path/'review.json'
    write_private(review,{'predictions_sha256':sha(p),'reference_sha256':sha(reference),'reviewer':'synthetic-independent-reviewer','reviewed_at':utcnow().isoformat(),'items':[{'id':target,'row_sha256':digest(row),'decisions':{k:{'status':'correct','evidence_refs':['https://example.org/independent-synthetic-record']} for k in ('identity','title','profile','email','phone','mailbox','fallback')}}]})
    report=adjudicate(prod_store,p,fr,labels,review,reference)
    assert report['counts']['joint']==report['counts']['email']==report['counts']['phone']==1
    assert report['counts']['mailbox']==report['counts']['fallback']==0
    assert report['benchmark_pass'] is False
    assert len(report['field_metrics'])==20
    assert report['field_metrics']['company_name']['discovery_credit_eligible'] is False
    assert report['field_metrics']['company_domain']['discovery_credit_eligible'] is False
    assert report['field_metrics']['contact_email_address']['correct']==1
    assert report['field_metrics']['company_name']['correct']==0  # No explicit independent decision.
    assert report['field_gate_pass'] is False
    # A fixture acquisition cannot be relabelled as live by editing predictions.
    fake=read_json(p);fake['mode']='actual_api';fake['predictions'][0]['live_discovery']=True
    fp=tmp_path/'fake-pred.json';ff=tmp_path/'fake-freeze.json';rv=tmp_path/'fake-review.json'
    write_private(fp,fake);freeze(fp,ff)
    reviewed=read_json(review);reviewed['predictions_sha256']=sha(fp);reviewed['reviewed_at']=utcnow().isoformat()
    write_private(rv,reviewed)
    forged=adjudicate(prod_store,fp,ff,labels,rv,reference)
    assert forged['trusted_live_rows']==0 and not forged['live_acquisition_evidence']
    assert forged['counts']['joint']==0 and not forged['benchmark_pass']
    # Revocation must invalidate even frozen, independently reviewed predictions.
    with prod_store.engine.begin() as c:
        c.execute(update(source_policies).where(source_policies.c.id==policy).values(enabled=False))
    result=adjudicate(prod_store,p,fr,labels,review,reference)
    assert result['counts']['joint']==result['counts']['email']==result['counts']['phone']==0
    # Reference bytes, not just asserted digest strings, are authoritative.
    with reference.open('a') as f:f.write('\n')
    with pytest.raises(ValueError,match='Reference file hash'):adjudicate(prod_store,p,fr,labels,review,reference)

def test_stage_error_does_not_hide_queued_work(prod_store,seeded):
    from lead_engine.contact_queue import enqueue,record_stage_failure
    company,ident,_,body=fixture(prod_store,seeded)
    enqueue(prod_store,ident)
    record_stage_failure(prod_store,ident,'publisher_search',RuntimeError('synthetic'))
    result=state(prod_store,ident)
    assert result['state']=='running' and result['stage_errors']['publisher_search']=='RuntimeError'
