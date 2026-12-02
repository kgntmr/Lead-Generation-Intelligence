from datetime import timedelta
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from lead_engine.contact_queue import run_request,register
from lead_engine.contact_export import project_company
from lead_engine.email_intelligence import project
from lead_engine.reverse_publisher_discovery import ReverseApproval,reverse_bindings
from lead_engine.publisher_discovery import proposals
from lead_engine.email_evaluation import evaluate
from lead_engine.mail_routing import check_with_policy
from lead_engine.store import claims
from test_contact_v05 import fixture
from test_email_intelligence import build,add
from test_multisource import approval,minimal_pdf
from test_publisher_discovery import permission

def test_reverse_search_only_reviewed_observed_email(prod_store,seeded):
    store=prod_store;company,ident,_,body=fixture(store,seeded)
    target,a,b=build(store,company)
    permitted=ReverseApproval(permission(limit=10),'synthetic external disclosure review',5)
    run_request(store,ident,fetcher=lambda *_:(b'<html>No contact records</html>',{}),
        reverse_approval=permitted,reverse_searcher=lambda *_:pytest.fail('Inferred address must not be sent'))
    with store.engine.begin() as c:
        store.claim(c,target,'professional_email_candidate',{'email':'elise.oconnor@example.org','origin':'published','association_reviewed':True},a,'reviewed published work email',object_id=company,status='accepted')
    calls=[]
    def lookup(a,query):
        calls.append(query)
        assert query=='"elise.oconnor@example.org"'
        return ['https://industry.example.net/news/appointment']
    result=run_request(store,ident,fetcher=lambda *_:pytest.fail('Collection replay'),reverse_approval=permitted,reverse_searcher=lookup)
    assert result['reverse_discovery']['states']=={'fixture_completed':1}
    assert result['reverse_discovery']['live_queries_completed']==0
    with store.engine.connect() as c:
        items=proposals(store,c,ident)
        assert len(items)==1 and items[0]['approval_state']=='review_required'
        assert len(list(c.execute(select(reverse_bindings))))==1
    run_request(store,ident,fetcher=lambda *_:pytest.fail('Collection replay'),reverse_approval=permitted,reverse_searcher=lambda *_:pytest.fail('Reverse replay'))
    assert len(calls)==1
    with store.engine.begin() as c:store.suppress(c,target,'synthetic objection')
    with store.engine.connect() as c:assert not proposals(store,c,ident)

def test_reviewed_same_profile_can_reconcile_source_scoped_ids(prod_store,seeded):
    store=prod_store;company,ident,_,body=fixture(store,seeded)
    target,a,b=build(store,company)
    with store.engine.begin() as c:
        second,_,_=add(store,c,company,b,'Elise','O’Connor','elise.oconnor@example.org','CFO',native='other-reviewed-source')
        for person,snap in ((target,a),(second,b)):
            store.claim(c,person,'professional_profile',{'url':'https://www.linkedin.com/in/synthetic-elise-example','identity_reviewed':True},snap,'explicit professional profile',object_id=company,status='accepted')
    with store.engine.connect() as c:
        result=project(store,c,company,body)
        assert len(result['people'])==1
        p=result['people'][0]
        assert set(p['identity_reconciliation']['equivalent_person_ids'])=={target,second}
        assert p['ranked_candidates'][0]['email']=='elise.oconnor@example.org'
        assert p['ranked_candidates'][0]['status']=='observed'
        assert project_company(store,c,company,body,ident)[0]['contact_email_address']=='elise.oconnor@example.org'

def test_duplicate_documents_do_not_inflate_evidence(prod_store,seeded):
    store=prod_store;company,ident,_,_=fixture(store,seeded)
    register(store,approval(company,'synthetic-prof-page','https://example.org/team',{'publisher_kind':'first_party','paths':['/team'],'max_documents':3},2))
    pages={'https://example.org/robots.txt':b'User-agent: *\nDisallow:\n',
           'https://example.org/team':b'<a href="/team/directors">Directors</a><a href="/team/management">Management</a>',
           'https://example.org/team/directors':b'<h1>Our leadership team</h1>',
           'https://example.org/team/management':b'<h1>Our leadership team</h1>'}
    r=run_request(store,ident,fetcher=lambda p,_:(pages[p['url']],{}))
    assert r['documents_researched']==2
    assert r['collection_diagnostics']['documents_retrieved']==3
    assert r['collection_diagnostics']['duplicate_documents']==1

def test_ocr_only_for_unreadable_pages(monkeypatch):
    from lead_engine import document_text
    calls=[]
    def fake(raw,indices):
        calls.append(indices)
        return {i:'Synthetic Example | CFO | Synthetic Industrial Foods Ltd' for i in indices}
    monkeypatch.setattr(document_text,'ocr_pages',fake)
    text=document_text.extract(minimal_pdf('Synthetic text'))
    assert 'OCR' not in text[0][0] and calls==[[]]
    blank=document_text.extract(minimal_pdf(''))
    assert calls[-1]==[0]
    assert 'OCR; review required' in blank[0][0]
    assert 'Synthetic Example' in blank[0][1]

def test_optional_spf_dmarc_are_not_mailbox_verification():
    class Resolver:
        def resolve(self,domain,rr):
            if rr=='MX':return [SimpleNamespace(exchange='mx.example.org.')]
            return [SimpleNamespace(strings=[b'v=dmarc1; p=reject' if domain.startswith('_dmarc.') else b'v=spf1 -all'])]
    r=check_with_policy('example.org',enabled=True,resolver=Resolver(),supplementary=True)
    assert r['status']=='MAIL_ROUTING_PRESENT'
    assert r['supplementary']=={'spf':'PRESENT','dmarc':'PRESENT'}
    assert r['mailbox_verification']=='NOT_CHECKED'
    assert r['mode']=='fixture'

def test_unknown_predictions_not_false_positives():
    truth={'cohort':'synthetic','items':[{'id':'one','independently_established_current_emails':['correct@example.org']}]}
    prediction={'cohort':'synthetic','mode':'contract','items':[{'id':'one','ranked_candidates':[{'email':'unlabelled@example.org','status':'inferred'}]}]}
    r=evaluate(prediction,truth)
    assert r['counts']['returned']==1 and r['counts']['false_positive_candidates']==0
    assert r['metrics']['top1_accuracy']['denominator']==0
    assert r['unevaluable_top1']==1
    truth['items'][0]['independently_rejected_emails']=['unlabelled@example.org','rejected@example.org']
    prediction['items'][0]['rejected_candidates']=['rejected@example.org']
    r=evaluate(prediction,truth)
    assert r['metrics']['top1_accuracy']['rate']==0
    assert r['metrics']['false_positive_rate_on_adjudicated_candidate_universe']['rate']==.5

def test_typed_graph_preserves_inferred_and_source_provenance(prod_store,seeded):
    from lead_engine.email_evidence_graph import build as graph
    store=prod_store;company,ident,_,body=fixture(store,seeded)
    target,a,b=build(store,company)
    with store.engine.connect() as c:
        view=project(store,c,company,body)
        result=graph(store,c,view,ident)
        kinds={n['kind'] for n in result['nodes']}
        assert {'Professional','Company','Domain','EmailAddress','EmailPattern','SourceDocument','Evidence','ResearchRun'}<=kinds
        relations={e['relationship'] for e in result['edges']}
        assert {'WORKS_FOR','USES_DOMAIN','HAS_INFERRED_CANDIDATE','FOLLOWS_PATTERN','PUBLISHED_IN','SUPPORTED_BY'}<=relations
        assert 'HAS_OBSERVED_EMAIL' not in relations
        assert result['inferences_persisted_as_facts'] is False
        assert not c.execute(select(claims).where(claims.c.subject_id==target,claims.c.predicate=='professional_email_candidate')).first()
