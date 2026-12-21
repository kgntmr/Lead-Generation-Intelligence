"""Research Studio contract tests with synthetic data; no real providers."""
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from lead_engine import sales_store as s, studio_model as m, sales_studio
from lead_engine import market_research_store as market
from test_sales_workspace import headers, enroll

def configure(monkeypatch):
    monkeypatch.setenv('KW_STUDIO_PROVIDERS',json.dumps([{'id':'test','label':'Test','base_url':'https://example.org/v1','model':'synthetic','key_env':'KW_STUDIO_KEY_TEST'}]))
    monkeypatch.setenv('KW_STUDIO_KEY_TEST','synthetic-test-secret')

def sample_response(req):
    body=json.loads(req.content)
    assert req.url.path=='/v1/chat/completions'
    data=json.loads(body['messages'][1]['content'])
    assert all(set(r)=={'candidate','employees_low','employees_high','revenue_low','revenue_high'} for r in data['candidates'])
    return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'decisions':[{'candidate':r['candidate'],'fit':m.expected(r),'next_action':'review'} for r in data['candidates']]})}}]})

def test_model_adapter(monkeypatch):
    configure(monkeypatch);p=m.providers()['test']
    result=m.evaluate(p,m.benchmark(),'qualification',transport=httpx.MockTransport(sample_response))
    assert result['agreement']==result['total']==6
    def bad(req):
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"decisions":[]}'}}]})
    with pytest.raises(ValueError):m.evaluate(p,m.benchmark(),'qualification',transport=httpx.MockTransport(bad))
    monkeypatch.setenv('KW_STUDIO_PROVIDERS',json.dumps([{'id':'test','label':'Test','base_url':'http://localhost:11434/v1','model':'synthetic','key_env':'KW_STUDIO_KEY_TEST'}]))
    with pytest.raises(ValueError):m.providers()
    assert m.providers(local=True)['test'].model=='synthetic'

def test_studio_owner_and_idempotency(app,auth,prod_store,monkeypatch):
    configure(monkeypatch);client=TestClient(app);h=headers(auth);rep=headers(auth,'sales','rep-one');enroll(client,h,'rep-one')
    calls=[]
    original=m.evaluate
    def execute(p,rows,objective):
        calls.append(rows)
        return original(p,rows,objective,transport=httpx.MockTransport(sample_response))
    monkeypatch.setattr(m,'evaluate',execute)
    body={'provider':'test','mode':'benchmark','request_key':'synthetic-1'}
    for path in ('config','runs'):
        assert client.get('/v1/sales/studio/'+path).status_code==401
        assert client.get('/v1/sales/studio/'+path,headers=rep).status_code==403
    assert client.post('/v1/sales/studio/runs',headers=rep,json=body).status_code==403
    cfg=client.get('/v1/sales/studio/config',headers=h)
    assert cfg.status_code==200 and 'synthetic-test-secret' not in cfg.text
    r=client.post('/v1/sales/studio/runs',headers=h,json=body)
    assert r.status_code==200,r.text
    assert r.json()['state']=='completed' and r.json()['result']['agreement']==6
    assert client.post('/v1/sales/studio/runs',headers=h,json=body).json()['id']==r.json()['id']
    assert len(calls)==1
    assert client.post('/v1/sales/studio/runs',headers=h,json=body|{'limit':3}).status_code==409
    other={'Authorization':'Bearer '+auth['token']('owner',sub='other-owner')}
    assert client.get('/v1/sales/studio/runs',headers=other).json()=={'items':[]}
    assert client.get('/v1/sales/studio/runs',headers=h).headers['cache-control']=='no-store'
    assert client.post('/v1/sales/studio/runs',headers=h,json=body|{'request_key':'synthetic-2','mode':'research'}).json()['state']=='empty'
    assert len(calls)==1

def test_studio_graph_numeric_only_and_blocked(app,auth,prod_store,monkeypatch):
    configure(monkeypatch)
    with prod_store.engine.begin() as c:
        c.execute(market.versions.insert().values(version=34,digest='a'*64,counts_json='{}',imported_at='2026-12-01'))
        for ident in ('company-a','company-b'):
            c.execute(market.nodes.insert().values(id=ident,version=34,kind='research_company',label='Synthetic '+ident,title='',payload_json='{"private":"not sent"}',industry_tags='|manufacturing|',employees_low=30,employees_high=50,revenue_low=6000000))
        c.execute(s.blocks.insert().values(id='company-b',kind='graph_suppression',at='2026-12-01'))
    original=m.evaluate
    monkeypatch.setattr(m,'evaluate',lambda p,rows,obj:original(p,rows,obj,transport=httpx.MockTransport(sample_response)))
    r=TestClient(app).post('/v1/sales/studio/runs',headers=headers(auth),json={'provider':'test','request_key':'research-1'}).json()
    assert r['graph_version']==34
    assert [d['company_id'] for d in r['result']['decisions']]==['company-a']
    assert r['result']['agreement']==1

@pytest.mark.e2e
def test_studio_browser(browser_server,auth,prod_store):
    from playwright.sync_api import sync_playwright,expect
    import os
    with sync_playwright() as pw:
        opts={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'):opts['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**opts);page=browser.new_page()
        page.goto(browser_server);page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'));page.get_by_role('button',name='Connect',exact=True).click()
        page.get_by_role('button',name='Research Studio').click()
        expect(page.get_by_text('No model configured.',exact=False)).to_be_visible()
        expect(page.get_by_role('button',name='Run assessment')).to_be_disabled()
        page.get_by_role('button',name='Knowledge graph').click()
        expect(page.locator('.studio-layout')).to_have_count(0)
        browser.close()
