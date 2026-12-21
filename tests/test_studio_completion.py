"""Frozen completion wave: synthetic evidence only, no network/credentials."""
import json
from datetime import datetime, timedelta, timezone
from dataclasses import replace
import httpx
import pytest
from lead_engine import studio_model as m, studio_discipline as d, studio_web as web
from lead_engine import studio_portable as portable

def provider(**kw):
    return replace(m.Provider('test','Test','https://example.org/v1','test',''),
                   input_price=1,output_price=2,max_cost=.02,**kw)

def response(req):
    body=json.loads(req.content)
    rows=json.loads(body['messages'][1]['content'])['candidates']
    return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'decisions':[
        dict(candidate=r['candidate'],fit=m.expected(r),next_action=d.next_action(r,m.expected(r))) for r in rows]})}}],
        'usage':{'prompt_tokens':200,'completion_tokens':100}})

def test_benchmark_and_budget():
    p=provider()
    result=m.evaluate(p,m.benchmark(),'qualification',transport=httpx.MockTransport(response))
    assert result['agreement']==result['action_agreement']==6
    assert result['estimated_cost']==pytest.approx(.0004)
    assert 'contact_attribution' in result['unmeasured']
    assert result['fingerprint']==d.fingerprint(p)
    with pytest.raises(ValueError,match='cost limit'):
        m.evaluate(replace(p,max_cost=0),m.benchmark(),'qualification',transport=httpx.MockTransport(lambda r:pytest.fail('dispatched')))
    with pytest.raises(ValueError,match='Context'):
        m.evaluate(replace(p,context_length=2048),m.benchmark(),'qualification',transport=httpx.MockTransport(lambda r:pytest.fail('dispatched')))

def test_routing_gate():
    p=provider();now=datetime.now(timezone.utc)
    result=m.evaluate(p,m.benchmark(),'qualification',transport=httpx.MockTransport(response))
    receipt=dict(mode='benchmark',state='completed',provider=p.id,completed=now.isoformat(),result=result)
    assert d.select_provider({p.id:p},[receipt],now)==p
    assert d.select_provider({p.id:replace(p,model='changed')},[receipt],now) is None
    assert d.select_provider({p.id:p},[receipt|{'completed':(now-timedelta(days=8)).isoformat()}],now) is None
    failed=receipt|{'completed':(now+timedelta(seconds=1)).isoformat(),'state':'failed','result':{}}
    assert d.select_provider({p.id:p},[receipt,failed],now+timedelta(seconds=2)) is None
    assert d.select_provider({p.id:p},[receipt|{'result':result|{'action_agreement':5}}],now) is None

def test_pdf_and_learning():
    raw=b'%PDF-fixture'
    facts=web.extract_pdf(raw,'https://example.org/annual-report.pdf','Synthetic Ltd',parser=lambda raw,kind:[
        ['page 1','Synthetic Ltd\nWe employ 45 people.\nWe use Power BI.'],
        ['page 2','Other company\nWe employ 999 people.']])
    assert len(facts)==2 and all(f['page']=='page 1' and f['review']=='pending' for f in facts)
    assert d.method_yields([(facts[0],'approved'),(facts[0],'approved'),(facts[1],'rejected')])=={
        'pdf_first_party_statement':{'approved':1,'rejected':1}}
    assert web.extract_pdf(b'not PDF','https://example.org/annual-report.pdf','Synthetic Ltd')==[]

def test_portable_input(tmp_path):
    p=tmp_path/'input.json'
    p.write_text(json.dumps(m.benchmark()))
    assert portable.read_rows(p)==m.benchmark()
    p.write_text(json.dumps([m.benchmark()[0]|{'person':'private'}]))
    with pytest.raises(ValueError):portable.read_rows(p)

def test_owner_auto_selection(app,auth,prod_store,monkeypatch):
    from fastapi.testclient import TestClient
    from test_sales_workspace import headers
    from lead_engine import market_research_store as market
    p=provider()
    monkeypatch.setattr(m,'providers',lambda **kw:{p.id:p})
    original=m.evaluate
    monkeypatch.setattr(m,'evaluate',lambda p,rows,obj:original(p,rows,obj,transport=httpx.MockTransport(response)))
    client=TestClient(app);h=headers(auth)
    monkeypatch.setenv('KW_STUDIO_AUTO_SELECT','1')
    assert not client.get('/v1/sales/studio/config',headers=h).json()['auto_available']
    body={'provider':'test','mode':'benchmark','request_key':'auto-baseline'}
    assert client.post('/v1/sales/studio/runs',headers=h,json=body).json()['state']=='completed'
    assert client.get('/v1/sales/studio/config',headers=h).json()['auto_available']
    with prod_store.engine.begin() as c:
        c.execute(market.versions.insert().values(version=34,digest='a'*64,counts_json='{}',imported_at='2026-12-01'))
        c.execute(market.nodes.insert().values(id='synthetic-company',version=34,kind='research_company',label='Synthetic company',title='',payload_json='{}',industry_tags='|manufacturing|',employees_low=30,employees_high=50,revenue_low=6000000))
    r=client.post('/v1/sales/studio/runs',headers=h,json={'provider':'auto','request_key':'auto-research'}).json()
    assert r['state']=='completed' and r['result']['selected_provider']=='test'
    other={'Authorization':'Bearer '+auth['token']('owner',sub='other-owner')}
    assert not client.get('/v1/sales/studio/config',headers=other).json()['auto_available']
    monkeypatch.delenv('KW_STUDIO_AUTO_SELECT')
    assert client.post('/v1/sales/studio/runs',headers=h,json={'provider':'auto','request_key':'auto-disabled'}).status_code==409
