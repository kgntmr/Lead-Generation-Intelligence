from datetime import date
import csv, json
import pytest
from sqlalchemy import select, func
from lead_engine.store import Store, claims, entities, snapshots
from lead_engine.ingestion import import_cro, import_filings, sector
from lead_engine.qualification import assess, assessment_for
from lead_engine.enrichment import mine_document, document_candidates, infer_candidates, rank_candidates, waterfall
from lead_engine.verification import verify_address, interpret_provider, dns_status
from lead_engine.graph import project, company_neighbors
from lead_engine.workflow import contact_research
from lead_engine.benchmark import evaluate

@pytest.fixture
def store():return Store('sqlite:///:memory:')

def test_ingestion_replay(store,tmp_path):
    p=tmp_path/'companies.csv';p.write_text('company_num,company_name,company_status,nace_v2_code\n1,Example Foods Limited,Normal,10.51\n2,Example Retail Limited,Normal,47.1\n3,Old Limited,Dissolved,46.1\n')
    a=import_cro(store,p);assert a['rows']==3 and a['candidate_rows']==1
    assert import_cro(store,p)['replayed']
    f=tmp_path/'filings.csv';f.write_text('company_num,submission_num,submissions_accounts_to_date,file_name\n1,7,2024-12-31,synthetic.pdf\n2,8,2024-12-31,synthetic2.pdf\n')
    assert import_filings(store,f)['linked']==1
    assert import_filings(store,f)['replayed']
    with store.engine.begin() as c:
        rows=store.resolve(c,'EXAMPLE FOODS LTD');assert len(rows)==1
        ident=rows[0]['id'];assert assessment_for(store,c,ident)['status']=='provisional'
        assert c.execute(select(func.count()).select_from(claims)).scalar_one()==2
        assert project(store,c,ident).number_of_nodes()>1
        store.suppress(c,ident,'objection');assert not store.resolve(c,'Example Foods Limited');assert project(store,c,ident).number_of_nodes()==0

def test_qualification():
    d={'country':'IE','sector':'manufacturing','turnover_eur':5000000,'employees_min':20,'employees_max':249,'period_end':'2025-12-31','headcount_date':'2026-01-01','scope':'legal_entity','employee_scope':'legal_entity','reviewed':True}
    dt=date(2026,6,1)
    assert assess(d,dt)[0]=='qualified'
    assert assess({**d,'turnover_eur':4999999},dt)[0]=='ineligible'
    assert assess({**d,'employees_min':19},dt)[0]=='provisional'
    assert assess({**d,'scope':'group'},dt)[0]=='provisional'
    assert assess({**d,'turnover_eur':float('nan')},dt)[0]=='provisional'
    assert assess(d,date(2030,1,1))[0]=='stale'

def test_source_and_inference_review(store):
    with store.engine.begin() as c:
        store.source(c,'x','Example','https://example.org')
        with pytest.raises(PermissionError):store.snapshot(c,'x','0'*64)
        store.source(c,'y','Example','https://example.org',True)
        snap=store.snapshot(c,'y','1'*64);p=store.entity(c,'person','test:1','Synthetic Person')
        claim=store.claim(c,p,'email',{'email':'synthetic@example.org'},snap,'row 1',status='inferred')
        with pytest.raises(ValueError):store.review(c,claim,'accepted')

def test_document_and_pattern(tmp_path):
    p=tmp_path/'team.html';p.write_text('<p>Alex Example <a href="mailto:alex.example@example.org">Email</a></p><p>Other Person other.person@example.org</p>')
    _,blocks=mine_document(p);out=document_candidates(blocks,'Alex','Example','example.org');assert len(out)==1 and out[0]['email']=='alex.example@example.org'
    obs=[{'first':f,'last':l,'email':f.lower()+'.'+l.lower()+'@example.org','source':'synthetic','origin_family':i,'status':'accepted'} for f,l,i in [('Jane','Sample','a'),('John','Tester','b')]]
    guessed=infer_candidates('Alex','Example','example.org',obs);assert guessed[0]['email']=='alex.example@example.org';assert guessed[0]['status']=='inferred';assert not infer_candidates('Alex','Example','example.org',obs[:1])
    assert rank_candidates(out+guessed)[0]['mailbox_status']=='not_tested'

def test_bounded_waterfall():
    r=waterfall([('one',['a','b']),('two',['a','c','d'])],lambda x:x,limit=3,max_workers=2);assert [x['task'] for x in r]==['a','b','c']

def test_dns_no_mailbox_claim():
    assert verify_address('alex@example.org')['mailbox']=='not_tested'
    assert verify_address('bad')['syntax']=='invalid'
    assert interpret_provider({'status':'valid','catch_all':True})=='catch_all_unknown_mailbox'
    assert interpret_provider({'status':'valid','mailbox_check':True,'catch_all':False})=='provider_reports_valid'

def test_graph_review_gate(store):
    with store.engine.begin() as c:
        store.source(c,'s','Synthetic','https://example.org',True);snap=store.snapshot(c,'s','2'*64)
        a=store.entity(c,'legal_entity','a','A');b=store.entity(c,'legal_entity','b','B');cl=store.claim(c,a,'supplies',{},snap,'line 1',object_id=b)
        assert company_neighbors(store,c,a)==[];store.review(c,cl,'accepted');assert company_neighbors(store,c,a)[0]['entity_id']==b
        store.suppress(c,b,'objection');assert not company_neighbors(store,c,a)

def test_contact_workflow(store,tmp_path):
    p=tmp_path/'team.txt';p.write_text('Alex Example alex.example@example.org')
    with store.engine.begin() as c:
        store.source(c,'s','Synthetic','https://example.org',True);snap=store.snapshot(c,'s','3'*64)
        a=store.entity(c,'legal_entity','a','A');b=store.entity(c,'person','b','Alex Example')
        store.claim(c,b,'works_at',{},snap,'line 1',object_id=a,status='accepted');store.claim(c,a,'mail_domain','example.org',snap,'line 1',status='accepted')
    docs=[{'source_id':'s','path':str(p)}]
    with pytest.raises(PermissionError):contact_research(store,b,a,'Alex','Example','example.org',docs)
    out=contact_research(store,b,a,'Alex','Example','example.org',docs,approved=True);assert out['documents_completed']==1 and out['candidates'][0]['email']=='alex.example@example.org'

def test_benchmark():
    result=evaluate({'1':['wrong@example.org','right@example.org']},{'1':'right@example.org','2':'other@example.org','3':''});assert result['reference_emails']==2 and result['top1_matches']==0 and result['top3_matches']==1
