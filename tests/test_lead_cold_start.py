"""Regression for the reported empty-graph Komova request, with no live network."""
import json
from datetime import datetime,timedelta,timezone
from dataclasses import asdict
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from lead_engine import demand,contact_queue,wake
from lead_engine.ingestion import import_cro
from lead_engine.live_cro import Approval,DATASETS,environment_approvals

@pytest.mark.parametrize('legacy_wake',[False,True])
def test_empty_request_recovery_after_registry_import(prod_store,auth,tmp_path,monkeypatch,legacy_wake):
    h={'Authorization':'Bearer '+auth['token']()}
    calls=[]
    monkeypatch.setattr(wake,'configured',lambda:True)
    # App closures bind wake helpers during construction; use a fresh app.
    monkeypatch.setattr(wake,'dispatch',lambda *args:calls.append(args))
    from lead_engine.api import create_app
    client=TestClient(create_app(prod_store,issuer=auth['issuer'],audience=auth['audience'],public_key=auth['public_key']))
    body={'request_key':'cold-start-recovery','query':'manufacturing companies in Ireland','sectors':['manufacturing'],'count':10,'title_ids':['finance.director']}
    response=client.post('/v1/lead-requests',json=body,headers=h)
    assert response.status_code==202
    rid=response.json()['id']
    base='/v1/lead-requests/'+rid
    first=client.post(base+'/advance',headers=h).json()
    assert first['state']=='completed' and first['scanned']==0
    assert first['selection_outcome']=='company_seed_required'
    assert first['research']['state']=='blocked_no_companies'
    assert not first['selection_retry_available'] and not calls
    assert client.post(base+'/research',headers=h).json()['blocker']=='company_seed_required'
    assert client.get(base+'/research',headers=h).json()['state']=='blocked_no_companies'
    assert client.post(base+'/advance',headers=h).json()==first
    with prod_store.engine.connect() as c:
        assert c.execute(select(func.count()).select_from(contact_queue.wakes)).scalar_one()==0

    if legacy_wake:
        # Simulate the old API having already woken an empty request. A later
        # registry seed must not strand this request behind its stale wake.
        contact_queue.request_wake(prod_store,'synthetic-operator',rid)
        assert contact_queue.enqueue(prod_store,rid)==0
        assert client.get(base,headers=h).json()['research']['state']=='blocked_no_companies'

    # Import from a synthetic approved registry-format snapshot; only
    # provisional status is warranted until actual size/turnover evidence.
    registry=tmp_path/'companies.csv'
    registry.write_text('company_num,company_name,company_status,nace_v2_code\n1,Alpha Foods Ltd,Normal,10.51\n2,Other Wholesale Ltd,Normal,46.1\n3,Inactive Ltd,Dissolved,10.51\n')
    assert import_cro(prod_store,registry)['unique_candidates']==2
    waiting=client.get(base,headers=h).json()
    assert waiting['selection_retry_available'] is True
    resumed=client.post(base+'/advance',headers=h).json()
    assert resumed['id']==rid and resumed['scanned']==2
    assert resumed['selection_outcome']=='qualification_shortfall'
    assert resumed['selected_companies']==1
    assert not resumed['qualified']
    assert [r['company'] for r in resumed['provisional']]==['Alpha Foods Ltd']
    assert calls==[(rid,)]
    client.post(base+'/advance',headers=h)
    assert calls==[(rid,)]
    assert client.post('/v1/lead-requests',json=body,headers=h).json()['id']==rid
    with prod_store.engine.connect() as c:
        assert c.execute(select(func.count()).select_from(demand.requests)).scalar_one()==1
    assert client.get(base,headers={'Authorization':'Bearer '+auth['token'](sub='other')}).status_code==404

def test_meaningful_company_keywords_not_removed(prod_store,tmp_path):
    p=tmp_path/'companies.csv'
    p.write_text('company_num,company_name,company_status,nace_v2_code\n1,Alpha Foods Ltd,Normal,10.51\n2,Beta Plastics Ltd,Normal,22.2\n')
    import_cro(prod_store,p)
    for query,expected in [('Alpha',1),('unknown product',0),('wholesale companies in Ireland',0)]:
        actor='actor-'+query
        r=demand.submit(prod_store,actor,demand.LeadRequest(request_key='keyword-test',query=query,sectors=['manufacturing'],count=10))
        demand.step(prod_store,actor,r)
        result=demand.status(prod_store,actor,r)
        assert result['selected_companies']==expected
        assert not result['selection_retry_available']
        if not expected:assert result['selection_outcome']=='no_matching_companies'

def test_live_mode_reports_receipts_not_configuration(prod_store,app,auth,monkeypatch,tmp_path):
    p=tmp_path/'companies.csv'
    p.write_text('company_num,company_name,company_status,nace_v2_code\n1,Alpha Foods Ltd,Normal,10.51\n')
    import_cro(prod_store,p)
    client=TestClient(app)
    h={'Authorization':'Bearer '+auth['token']()}
    rid=client.post('/v1/lead-requests',json={'request_key':'live-mode-test'},headers=h).json()['id']
    base='/v1/lead-requests/'+rid
    demand.step(prod_store,'synthetic-operator',rid)
    before=client.get(base,headers=h).json()
    assert before['selection_mode']==before['mode']=='existing_graph_only'
    assert before['live_discovery'] is False
    monkeypatch.setattr(contact_queue,'state',lambda *_:{'state':'source_review_required','live_discovery':False,'publisher_discovery':{'live_queries_completed':1}})
    searched=client.get(base,headers=h).json()
    assert searched['live_discovery'] and searched['mode']=='existing_graph_with_live_publisher_search'
    assert searched['selection_mode']=='existing_graph_only'
    monkeypatch.setattr(contact_queue,'state',lambda *_:{'state':'completed','live_discovery':True})
    collected=client.get(base,headers=h).json()
    assert collected['live_discovery'] and collected['mode']=='existing_graph_with_live_collection'

def test_cro_company_seed_independent_approval(monkeypatch):
    def manifest(name):
        pkg,rid,filename=DATASETS[name]
        return Approval(name,f'https://opendata.cro.ie/dataset/{pkg}/resource/{rid}/download/{filename}',
            'synthetic-owner',(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())
    companies=manifest('companies')
    monkeypatch.setenv('KW_CRO_COMPANIES_APPROVAL',json.dumps(asdict(companies)))
    monkeypatch.delenv('KW_CRO_FILINGS_APPROVAL',raising=False)
    assert environment_approvals('companies')==[companies]
    with pytest.raises(KeyError):environment_approvals()
    monkeypatch.setenv('KW_CRO_COMPANIES_APPROVAL',json.dumps(asdict(manifest('filings_2024'))))
    with pytest.raises(PermissionError):environment_approvals('companies')
