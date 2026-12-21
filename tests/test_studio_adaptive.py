"""Frozen A1–A7: controlled adaptive actions and private benchmark."""
import json,time
import httpx
import pytest
from fastapi.testclient import TestClient
from lead_engine import studio_adaptive as a,studio_model as model,studio_web as web,acquisition
from lead_engine.studio_adaptive_benchmark import compare
from test_sales_workspace import headers
from test_studio_web import approval,seed

def provider():
    return model.Provider('test','Test','https://model.example.org','fixture','fake',8192,1200,('chat','json'),1,1,.03)

def mock_transport(choices,calls):
    def handler(req):
        body=json.loads(req.content);payload=json.loads(body['messages'][1]['content'])
        calls.append(payload)
        assert req.url.host=='model.example.org'
        assert '@' not in json.dumps(payload) and 'https:' not in json.dumps(payload) and 'Synthetic' not in json.dumps(payload)
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(choices.pop(0))}}],'usage':{'prompt_tokens':200,'completion_tokens':20}})
    return httpx.MockTransport(handler)

def test_bounded_planner(monkeypatch):
    monkeypatch.setenv('KW_STUDIO_ADAPTIVE_ENABLED','1')
    calls=[];p=a.Planner(provider(),[],mock_transport([{'choice':2},{'choice':1,'url':'https://evil.example'},{'choice':0}],calls))
    row={'company':'Synthetic Co','website':'https://example.org','existing':{'employees':[None,None],'revenue_eur':[None,None]}}
    result={'facts':[],'sources':[]};queue=['https://example.org/about','https://example.org/financial-results']
    assert p.choose(row,result,queue,time.monotonic()+15,lambda:True)==2
    assert calls[0]['actions']==[{'choice':1,'kind':'company_page'},{'choice':2,'kind':'financial_page'}]
    assert p.choose(row,result,queue,time.monotonic()+15,lambda:True)==0
    assert p.attempts[-1]['state']=='invalid_or_unavailable'
    assert p.choose(row,result,queue,time.monotonic()+15,lambda:True)==0
    assert p.choose(row,result,queue,time.monotonic()+15,lambda:True)==0
    assert len(calls)==3 and p.reserved<=p.provider.max_cost
    from dataclasses import replace
    q=a.Planner(replace(provider(),max_cost=0),[],mock_transport([],[]))
    assert q.choose(row,result,queue,time.monotonic()+15,lambda:True)==0 and not q.attempts
    assert a.Planner(provider(),[],mock_transport([],[])).choose(row,result,queue,time.monotonic()+15,lambda:False)==0

def test_adaptive_owner_run(app,auth,prod_store,monkeypatch):
    approval(monkeypatch);seed(prod_store)
    monkeypatch.setenv('KW_STUDIO_ADAPTIVE_ENABLED','1')
    monkeypatch.setenv('KW_STUDIO_KEY_TEST','fake')
    monkeypatch.setenv('KW_STUDIO_PROVIDERS',json.dumps([{'id':'test','label':'Test','base_url':'https://model.example.org','model':'fixture','key_env':'KW_STUDIO_KEY_TEST','input_price':1,'output_price':1,'max_cost':.03}]))
    calls=[];model_calls=[];real=a.Planner
    monkeypatch.setattr(a,'Planner',lambda p,h:real(p,h,mock_transport([{'choice':2},{'choice':0}],model_calls)))
    def fetch(p,runtime,**kw):
        u=p['url'];calls.append(u)
        if u.endswith('/robots.txt'):return b'User-agent: *\nDisallow:',{}
        if u.endswith('/financial-results'):return '<main><p>Our annual turnover is €9 million.</p></main>'.encode(),{}
        if u.endswith('/about') and 'company-a.example.org' in u:pytest.fail('Model selected other link')
        return b'<main><p>We employ 45 people.</p><a href="/about">About</a><a href="/financial-results">Financial</a><a href="https://evil.example.org/about">External</a><p>private@example.org</p></main>',{}
    monkeypatch.setattr(acquisition,'fetch',fetch)
    monkeypatch.setattr(web.time,'sleep',lambda delay:None)
    client=TestClient(app);h=headers(auth)
    body={'provider':'test','mode':'adaptive_web','request_key':'adaptive-01','limit':1}
    rep=headers(auth,'sales','rep-one')
    assert client.post('/v1/sales/studio/runs',headers=rep,json=body).status_code==403
    monkeypatch.setenv('KW_STUDIO_ADAPTIVE_ENABLED','0')
    assert client.post('/v1/sales/studio/runs',headers=h,json=body).status_code==409
    monkeypatch.setenv('KW_STUDIO_ADAPTIVE_ENABLED','1')
    assert client.get('/v1/sales/studio/config',headers=h).json()['adaptive_enabled']
    r=client.post('/v1/sales/studio/runs',headers=h,json=body)
    assert r.status_code==200,r.text
    item=client.get('/v1/sales/studio/runs',headers=h).json()['items'][0]
    assert item['state']=='completed',item
    out=item['result'];assert out['fetches']<=web.MAX_FETCHES
    assert out['adaptive']['attempts'][0]['choice']==2
    assert out['adaptive']['attempts'][1]['choice']==0
    assert {f['field'] for f in out['companies'][0]['facts']}=={'employees','revenue_eur'}
    assert not any('evil' in u or u.endswith('/about') for u in calls)
    assert 'private@example.org' not in json.dumps(item)
    fact=out['companies'][0]['facts'][0]
    assert client.post('/v1/sales/studio/review',headers=h,json={'run_id':item['id'],'fact_id':fact['id'],'decision':'approved','expected_revision':0}).status_code==200
    before=len(calls)
    assert client.post('/v1/sales/studio/runs',headers=h,json=body).json()['id']==item['id']
    assert len(calls)==before
    assert client.post('/v1/sales/studio/runs',headers=h,json=body|{'request_key':'adaptive-02','mode':'web','provider':'public_web'}).status_code==200
    assert not any("company-a.example.org" in u for u in calls[before:]) # shared cooldown; next firm allowed

def test_50_case_comparison():
    fact={'field':'employees','value':[30,40],'source':'https://example.org/about','sha256':'a'*64}
    rows=[{'candidate':f'C{i:02}','facts':[fact]} for i in range(1,51)]
    labels={'adjudicator':'synthetic fixture','cases':rows}
    first={'model':'A','effort':'unknown','cases':rows,'elapsed_ms':100,'estimated_cost':None}
    second=first|{'model':'B','cases':rows[:-1]+[rows[-1]|{'facts':[]}]}
    r=compare(labels,[first,second])
    assert r['results'][0]['matched_facts']==50 and r['results'][1]['missed_labelled_facts']==1
    assert r['results'][1]['companies_with_evidence']==49
    with pytest.raises(ValueError):compare(labels,[first,second|{'cases':rows[:-1]}])
