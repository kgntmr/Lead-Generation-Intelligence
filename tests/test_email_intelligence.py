from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
import json
import pytest
import dns.resolver,dns.exception
from sqlalchemy import select,update
from fastapi.testclient import TestClient
from lead_engine.store import claims,Store
from lead_engine.email_patterns import variants,learn,business_email
from lead_engine.email_intelligence import project,pattern_receipts,research_receipts
from lead_engine.contact_export import project_company
from lead_engine.contact_queue import run_request
from lead_engine.demand import LeadRequest,submit,step
from lead_engine.mail_routing import check
from lead_engine.api import create_app
from test_contact_v05 import fixture

def add(store,c,company,snap,first,last,email=None,title='Operations Manager',native=None):
    pid=store.entity(c,'person',native or 'synthetic:'+first+last,first+' '+last)
    role=store.claim(c,pid,'works_at',{'title':title,'first_name':first,'last_name':last},snap,'explicit staff record',object_id=company,status='accepted')
    eid=None
    if email:
        eid=store.claim(c,pid,'professional_email_candidate',{'email':email,'origin':'published','association_reviewed':True},snap,'explicit work address',object_id=company,status='accepted')
    return pid,role,eid

def build(store,company):
    with store.engine.begin() as c:
        store.source(c,'email-examples-a','Synthetic Company','https://example.org/staff',True,'example.org')
        store.source(c,'email-examples-b','Synthetic Industry','https://industry.example.net/staff',True,'industry.example.net')
        a=store.snapshot(c,'email-examples-a','a'*64)
        b=store.snapshot(c,'email-examples-b','b'*64)
        store.claim(c,company,'mail_domain','example.org',a,'reviewed company domain',status='accepted')
        store.claim(c,company,'mail_domain','example.net',a,'reviewed regional domain',status='accepted')
        add(store,c,company,a,'Jane','Sample','jane.sample@example.org')
        add(store,c,company,a,'John','Tester','john.tester@example.org')
        add(store,c,company,b,'Alice','Walker','alice.walker@example.org')
        target,_,_=add(store,c,company,a,'Elise','O’Connor',title='CFO')
    return target,a,b

def test_patterns_and_inferred_not_exported(prod_store,seeded):
    company,ident,_,body=fixture(prod_store,seeded)
    target,a,b=build(prod_store,company)
    run_request(prod_store,ident,fetcher=lambda *_:(b'<html>No contact records</html>',{}))
    with prod_store.engine.connect() as c:
        r=project(prod_store,c,company,body,include_mailbox=True)
        p=next(x for x in r['people'] if x['person_id']==target)
        assert p['final_enrichment_status']=='INFERRED_STRONG_PATTERN'
        assert p['ranked_candidates'][0]['email']=='elise.oconnor@example.org'
        assert p['ranked_candidates'][0]['mailbox_verification']=='NOT_CHECKED'
        assert p['ranked_candidates'][0]['domain_validation']['status']=='NOT_CHECKED'
        assert len(p['ranked_candidates'][0]['pattern_evidence_ids'])==6
        assert p['candidate_company_domains']==['example.net','example.org']
        assert project_company(prod_store,c,company,body,ident)[0]['contact_email_address']==''
        receipts=list(c.execute(select(pattern_receipts)).mappings())
        assert len(receipts)==1 and 'elise.oconnor' not in receipts[0]['evidence_json']
        assert len(list(c.execute(select(research_receipts))))==1
        baseline=project(prod_store,c,company,body,methods=set())
        assert baseline['people'][0]['ranked_candidates']==[]
    with prod_store.engine.begin() as c:
        person=c.execute(select(claims.c.subject_id).where(claims.c.object_id==company,claims.c.predicate=='professional_email_candidate',claims.c.value_json.contains('jane.sample@example.org'))).scalar_one()
        prod_store.suppress(c,person,'objection')
    with prod_store.engine.connect() as c:
        p=project(prod_store,c,company,body)['people'][0]
        assert p['final_enrichment_status']=='INFERRED_WEAK_PATTERN'
        assert p['ranked_candidates'][0]['support_count']==2

def test_conflicting_domains_names_and_observed_priority(prod_store,seeded):
    company,ident,_,body=fixture(prod_store,seeded)
    target,a,b=build(prod_store,company)
    with prod_store.engine.begin() as c:
        prod_store.claim(c,target,'professional_email_candidate',{'email':'elise.oconnor@example.net','origin':'published','association_reviewed':True},a,'explicit regional mailbox',object_id=company,status='accepted')
    with prod_store.engine.connect() as c:
        p=project(prod_store,c,company,body)['people'][0]
        assert p['ranked_candidates'][0]['status']=='observed' and p['selected_company_domain']=='example.net'
        assert project_company(prod_store,c,company,body,ident)[0]['contact_email_address']=='elise.oconnor@example.net'
    with prod_store.engine.begin() as c:
        add(prod_store,c,company,a,'Elise','O’Connor',title='CFO',native='other-unresolved-same-name')
    with prod_store.engine.connect() as c:
        assert all(p['final_enrichment_status']=='CONFLICTING_EVIDENCE' for p in project(prod_store,c,company,body)['people'])
        assert all(not row['contact_email_address'] for row in project_company(prod_store,c,company,body,ident))

def test_cross_employer_reverse_conflict_and_no_parent_domain(prod_store,seeded):
    company,ident,_,body=fixture(prod_store,seeded)
    target,a,b=build(prod_store,company)
    other=seeded['b']
    with prod_store.engine.begin() as c:
        prod_store.claim(c,target,'professional_email_candidate',{'email':'elise.oconnor@example.org','origin':'published','association_reviewed':True},a,'work email',object_id=company,status='accepted')
        add(prod_store,c,other,b,'Other','Person','elise.oconnor@example.org')
        prod_store.claim(c,other,'mail_domain','unrelated.example.com',b,'separate legal company domain',status='accepted')
        prod_store.claim(c,company,'part_of',{},a,'parent association',object_id=other,status='accepted')
    with prod_store.engine.connect() as c:
        p=project(prod_store,c,company,body)['people'][0]
        assert p['final_enrichment_status']=='CONFLICTING_EVIDENCE'
        assert 'unrelated.example.com' not in p['candidate_company_domains']

def test_stale_and_unreviewed_evidence_excluded(prod_store,seeded):
    company,ident,_,body=fixture(prod_store,seeded)
    target,a,b=build(prod_store,company)
    with prod_store.engine.begin() as c:
        c.execute(update(claims).where(claims.c.predicate=='professional_email_candidate',claims.c.object_id==company).values(observed_at=(datetime.now(timezone.utc)-timedelta(days=61)).isoformat()))
        prod_store.claim(c,target,'professional_email_candidate',{'email':'elise.oconnor@example.org','origin':'published','association_reviewed':False},a,'pending address',object_id=company,status='pending')
    with prod_store.engine.connect() as c:
        p=project(prod_store,c,company,body)['people'][0]
        assert not p['ranked_candidates']

def test_pattern_normalization_and_syndication():
    rules=variants('Élise-Marie','O’Connor-Smith')
    assert rules['first.last']=='elisemarie.oconnorsmith'
    assert rules['first.last:keep-hyphen']=='elise-marie.oconnor-smith'
    assert len(variants('Alice','Walker'))==12
    assert business_email('finance@example.org','example.org') is None
    assert business_email('no-reply@example.org','example.org') is None
    rows=[]
    for i,(f,l) in enumerate([('Jane','Sample'),('John','Tester'),('Alice','Walker')]):
        rows.append(dict(person_id=str(i),first=f,last=l,email=f.lower()+'.'+l.lower()+'@example.org',claim_id='claim'+str(i),role_id='role'+str(i),origin_family='publisher'+str(i),snapshot_hash='identical syndicated content',observed_at='2026-01-01'))
    p=learn(rows,'example.org')[0]
    assert p['confidence']=='weak' and p['distinct_documents']==1 and p['support_count']==3
    assert learn(rows[:1],'example.org')==[]

class Resolver:
    def __init__(self,answers):self.answers=answers
    def resolve(self,domain,rr):
        a=self.answers[rr]
        if isinstance(a,Exception):raise a
        return a

@pytest.mark.parametrize('answers,status',[
    ({'MX':[SimpleNamespace(exchange='mx.example.org.')]},'MAIL_ROUTING_PRESENT'),
    ({'MX':[SimpleNamespace(exchange='.')]},'NO_MAIL_SERVICE'),
    ({'MX':dns.resolver.NXDOMAIN()},'DOMAIN_NOT_FOUND'),
    ({'MX':dns.exception.Timeout()},'DNS_TEMPORARY_FAILURE'),
    ({'MX':PermissionError()},'DNS_CHECK_BLOCKED'),
    ({'MX':dns.resolver.NoAnswer(),'A':[object()]},'MAIL_ROUTING_PRESENT'),
    ({'MX':dns.resolver.NoAnswer(),'A':dns.resolver.NoAnswer(),'AAAA':dns.resolver.NoAnswer()},'NO_MAIL_SERVICE')])
def test_dns_distinct_statuses(answers,status):
    r=check('example.org',enabled=True,resolver=Resolver(answers))
    assert r['status']==status and r['mode']=='fixture' and r['mailbox_verification']=='NOT_CHECKED'
    assert check('example.org')['status']=='NOT_CHECKED'

def test_private_endpoint_owner_only(prod_store,seeded,auth):
    company,_,_,body=fixture(prod_store,seeded)
    build(prod_store,company)
    ident=submit(prod_store,'synthetic-operator',LeadRequest(count=1,request_key='email-owner-test',only_new=False,account_ids=[company]))
    step(prod_store,'synthetic-operator',ident)
    app=create_app(prod_store,issuer=auth['issuer'],audience=auth['audience'],public_key=auth['public_key'],contact_reader=prod_store)
    with TestClient(app) as c:
        path='/v1/lead-requests/'+ident+'/email-intelligence'
        assert c.get(path).status_code==401
        r=c.get(path,headers={'Authorization':'Bearer '+auth['token']('owner')})
        assert r.status_code==200 and r.json()['inferences_are_not_contact_addresses']
        assert r.json()['items'][0]['people'][0]['ranked_candidates'][0]['status']=='inferred'


def test_separate_website_and_mail_domain_discovery(prod_store,seeded):
    from lead_engine.contact_queue import register
    from lead_engine.contact_review import accept
    from lead_engine.email_intelligence import domains
    company,ident,_,body=fixture(prod_store,seeded)
    with prod_store.engine.begin() as c:
        prod_store.claim(c,company,'website_domain','website.example.com',seeded['snap'],'reviewed corporate website',status='accepted')
    manifest={'company_id':company,'source_id':'synthetic-domain-discovery','url':'https://website.example.com/contact','approved_by':'synthetic reviewer','licence':'fixture','purpose':'professional business contact research','expires_at':(datetime.now(timezone.utc)+timedelta(days=7)).isoformat(),'allowed_fields':['mail_domain_discovery'],'domain':'website.example.com','permission_ref':'synthetic terms review','version':1}
    register(prod_store,manifest)
    org={'@type':'Organization','name':'Synthetic Industrial Foods Ltd','email':'info@regional.example.net'}
    raw=('<script type="application/ld+json">'+json.dumps(org)+'</script>').encode()
    run_request(prod_store,ident,fetcher=lambda *_:(raw,{}))
    with prod_store.engine.connect() as c:
        pending=c.execute(select(claims.c.id).where(claims.c.subject_id==company,claims.c.predicate=='mail_domain',claims.c.status=='pending')).scalar_one()
        assert 'regional.example.net' not in domains(prod_store,c,company)
        assert 'website.example.com' not in domains(prod_store,c,company)
    accept(prod_store,pending,'synthetic reviewer')
    with prod_store.engine.connect() as c:
        assert 'regional.example.net' in domains(prod_store,c,company)
        assert 'website.example.com' not in domains(prod_store,c,company)

def test_explicit_nonpattern_published_email_and_publication_date():
    from lead_engine.contact_documents import parse_visible,parse_text_records
    from lead_engine.contact_pages import publication_date
    raw=b'<meta property="article:published_time" content="2026-01-15T12:00:00Z"><h1>Our leadership team</h1><div class="team-card"><h3>Alice Example</h3><p class="role">CFO</p><a href="mailto:alexander@example.org">Email</a></div>'
    rows=parse_visible(raw,'example.org','Synthetic Industrial Foods Ltd',['finance.cfo'],first_party=True)
    assert rows[0]['email']=='alexander@example.org'
    assert publication_date(raw)=='2026-01-15'
    rows=parse_text_records([('page 1','Alice Example | CFO | Synthetic Industrial Foods Ltd | alexander@example.org')],'example.org','Synthetic Industrial Foods Ltd',['finance.cfo'],'equivalent',())
    assert rows[0]['email']=='alexander@example.org'


def test_projection_baseline_full_ablation_without_label_access(prod_store,seeded):
    from lead_engine.email_experiments import run,inputs
    from lead_engine.email_evaluation import evaluate
    company,_,_,_=fixture(prod_store,seeded);target,_,_=build(prod_store,company)
    manifest={'cohort':'synthetic-fixture','items':[{'id':'one','company_id':company,'person_id':target}]}
    runs=run(prod_store,manifest)
    assert len(runs)==7
    # Truth is independently supplied only after prediction generation.
    truth={'cohort':'synthetic-fixture','items':[{'id':'one','independently_established_current_emails':['elise.oconnor@example.org']}]}
    baseline=evaluate(runs['baseline_observed_only'],truth);full=evaluate(runs['full'],truth)
    assert baseline['counts']['returned']==0
    assert full['counts']['top1_correct']==1 and full['counts']['inferred']==1
    assert full['counts']['independent_mailbox_positive']==0
    for name in ('without_pattern','without_generation'):
        assert evaluate(runs[name],truth)['counts']['returned']==0
    assert runs['full']['mode']=='warm_graph_projection'
    with pytest.raises(ValueError):inputs(manifest,manifest)
    contaminated={'cohort':'synthetic-fixture','items':[{**manifest['items'][0],'email':'elise.oconnor@example.org'}]}
    with pytest.raises(ValueError):inputs(contaminated)
