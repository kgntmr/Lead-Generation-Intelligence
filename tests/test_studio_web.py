"""Public company web research: synthetic pages, no live external calls."""
import json
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from sqlalchemy import select
from lead_engine import sales_store as s, market_research_store as market, studio_web as web, acquisition, sales_studio, studio_model
from test_sales_workspace import headers,enroll

def approval(monkeypatch,dirs=()):
    monkeypatch.setenv('KW_STUDIO_WEB_APPROVAL',json.dumps({'approved_by':'synthetic-owner','permission_ref':'synthetic-approved','expires_at':(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),'directories':list(dirs)}))

def seed(store):
    with store.engine.begin() as c:
        c.execute(market.versions.insert().values(version=34,digest='a'*64,counts_json='{}',imported_at='2026-12-01'))
        for ident in ('company-a','company-b','company-c'):
            c.execute(market.nodes.insert().values(id=ident,version=34,kind='research_company',label='Synthetic '+ident,title='',payload_json='{}',industry_tags='|manufacturing|'))
            host=ident+'.example.org'
            raw={'locator':'https://'+host+'/about','value_json':json.dumps({'basis':'observed','reported':'https://'+host+'/'}),'status':'pending'}
            c.execute(market.claims.insert().values(id='site-'+ident,version=34,subject_id=ident,predicate='website',status='pending',basis='observed',directed=False,source_host=host,payload_json=json.dumps(raw)))
        c.execute(s.blocks.insert().values(id='company-b',kind='graph_suppression',at='2026-12-01'))

HOME=b'<html><body><main><p>We employ 45 people.</p><a href="/about">About</a><a href="/team">Team</a><a href="https://evil.example.org/about">External</a><p>Alice alice@example.org</p></main></body></html>'
ABOUT=b'<html><body><main><p>Our annual turnover is EUR 9 million.</p><p>Our annual turnover is \xe2\x82\xac6 million.</p></main></body></html>'
DIRECTORY=b'<script type="application/ld+json">{"@graph":[{"@type":"Organization","name":"Synthetic New Ltd","url":"https://new.example.org/"},{"@type":"Person","name":"Ignored","url":"https://person.example.org/"}]}</script>'

def fake_fetch(calls):
    def fetch(p,runtime,**kwargs):
        u=p['url'];calls.append(u)
        assert p['purpose']=='public company market intelligence'
        assert kwargs['max_bytes']==web.MAX_PAGE
        if u.endswith('/robots.txt'):
            return (b'User-agent: *\nDisallow: /' if 'company-c' in u else b'User-agent: *\nDisallow: /team'),{}
        if 'directory.example.org' in u:return DIRECTORY,{}
        if u.endswith('/about'):return ABOUT,{}
        if u=='https://company-a.example.org/':return HOME,{}
        raise AssertionError('Unexpected URL '+u)
    return fetch

def test_web_source_policy_extraction_and_review(app,auth,prod_store,monkeypatch):
    approval(monkeypatch,['https://directory.example.org/list'])
    seed(prod_store);calls=[];monkeypatch.setattr(acquisition,'fetch',fake_fetch(calls))
    client=TestClient(app);h=headers(auth);rep=headers(auth,'sales','rep-one');enroll(client,h,'rep-one')
    body={'provider':'public_web','mode':'web','request_key':'web-test-01','limit':3}
    assert client.post('/v1/sales/studio/runs',headers=rep,json=body).status_code==403
    assert client.get('/v1/sales/studio/config',headers=h).json()['web_enabled']
    r=client.post('/v1/sales/studio/runs',headers=h,json=body)
    assert r.status_code==200,r.text
    assert r.json()['state']=='running'
    item=client.get('/v1/sales/studio/runs',headers=h).json()['items'][0]
    assert item['state']=='completed',item
    result=item['result'];assert result['fetches']<=web.MAX_FETCHES
    assert {'company-a','company-c'}=={x['company_id'] for x in result['companies']}
    facts=next(x['facts'] for x in result['companies'] if x['company_id']=='company-a')
    assert {(f['field'],f['low'],f['high']) for f in facts}=={('employees',45,45),('revenue_eur',6000000,6000000)}
    assert all(f['review']=='pending' for f in facts)
    assert result['discovery_candidates'][0]['company']=='Synthetic New Ltd'
    assert len(result['discovery_candidates'])==1
    assert not any('evil' in x or '/team' in x or 'company-b' in x for x in calls)
    assert not any('company-c.example.org/'==x.split('https://')[-1] for x in calls)
    assert 'alice@example.org' not in json.dumps(result)
    before=len(calls)
    assert client.post('/v1/sales/studio/runs',headers=h,json=body).json()['id']==item['id']
    assert len(calls)==before
    second=client.post('/v1/sales/studio/runs',headers=h,json=body|{'request_key':'web-test-02'})
    assert second.status_code==200
    assert len(calls)==before # same domains deferred for 24 hours
    fact=facts[0]
    payload={'run_id':item['id'],'fact_id':fact['id'],'decision':'approved','expected_revision':0}
    assert client.post('/v1/sales/studio/review',headers=rep,json=payload).status_code==403
    other={'Authorization':'Bearer '+auth['token']('owner',sub='other-owner')}
    assert client.post('/v1/sales/studio/review',headers=other,json=payload).status_code==404
    assert client.post('/v1/sales/studio/review',headers=h,json=payload).json()['revision']==1
    assert client.post('/v1/sales/studio/review',headers=h,json=payload).status_code==409
    detail=client.post('/v1/sales/graph/detail',headers=h,json={'id':'company-a'})
    assert detail.status_code==200,detail.text
    assert detail.json()['studio_evidence'][0]['id']==fact['id']
    with s.transaction(prod_store,{'sub':'operator','roles':['owner']}) as c:
        rows=sales_studio.overlay(c,{'sub':'operator','roles':['owner']},'company-a',34)
        assert len(rows)==1 and rows[0]['field']==fact['field']
        row={'employees_low':None,'employees_high':None,'revenue_low':None,'revenue_high':None}
        sales_studio.apply_missing(c,{'sub':'operator','roles':['owner']},row,'company-a',34)
        assert row[('employees' if fact['field']=='employees' else 'revenue')+'_low']==fact['low']
        assert c.execute(select(market.nodes.c.employees_low).where(market.nodes.c.id=='company-a')).scalar_one() is None
    with prod_store.engine.begin() as c:c.execute(s.blocks.insert().values(id='company-a',kind='graph_suppression',at='2026-12-01'))
    assert client.post('/v1/sales/studio/review',headers=h,json=payload|{'expected_revision':1}).status_code==404
    assert all(x['company_id']!='company-a' for run in client.get('/v1/sales/studio/runs',headers=h).json()['items'] for x in run['result']['companies'])

def test_web_disabled_and_limits(app,auth,prod_store,monkeypatch):
    monkeypatch.delenv('KW_STUDIO_WEB_APPROVAL',raising=False)
    client=TestClient(app);h=headers(auth)
    body={'provider':'public_web','mode':'web','request_key':'web-test-01','limit':3}
    assert client.post('/v1/sales/studio/runs',headers=h,json=body).status_code==409
    approval(monkeypatch)
    assert client.post('/v1/sales/studio/runs',headers=h,json=body|{'limit':4}).status_code==422
    assert client.post('/v1/sales/studio/runs',headers=h,json=body|{'provider':'any_other'}).status_code==422

def test_structured_evidence_no_foreign_company():
    raw=b'<script type="application/ld+json">{"@graph":[{"@type":"Organization","name":"Synthetic Ltd","url":"https://example.org/","numberOfEmployees":{"minValue":20,"maxValue":50},"annualRevenue":{"currency":"EUR","value":6000000}},{"@type":"Organization","name":"Other","url":"https://example.org/","numberOfEmployees":999},{"@type":"Person","name":"Synthetic Ltd","url":"https://example.org/","numberOfEmployees":123}]}</script>'
    facts,_=web.extract(raw,'https://example.org/','Synthetic Ltd')
    assert [(f['field'],f['low'],f['high']) for f in facts]==[('employees',20,50),('revenue_eur',6000000,6000000)]

def test_mcp_web_run(prod_store,auth,monkeypatch):
    from lead_engine.api import create_app
    approval(monkeypatch);seed(prod_store)
    monkeypatch.setenv('KW_MCP_ENABLED','1')
    monkeypatch.setenv('KW_STUDIO_MCP_WEB','1')
    monkeypatch.delenv('KW_STUDIO_MCP_EXECUTE',raising=False)
    monkeypatch.setattr(acquisition,'fetch',fake_fetch([]))
    app=create_app(prod_store,issuer=auth['issuer'],audience=auth['audience'],public_key=auth['public_key'])
    client=TestClient(app);h=headers(auth)
    def rpc(method,args={}):
        return client.post('/mcp',headers=h,json={'jsonrpc':'2.0','id':1,'method':method,'params':args}).json()
    schema=next(t['inputSchema'] for t in rpc('tools/list')['result']['tools'] if t['name']=='studio_run')
    assert schema['properties']['mode']['enum']==['web']
    body={'provider':'public_web','mode':'web','request_key':'web-test-mcp','limit':1}
    r=rpc('tools/call',{'name':'studio_run','arguments':body})
    assert not r['result']['isError']
    r=rpc('tools/call',{'name':'studio_runs','arguments':{}})
    assert json.loads(r['result']['content'][0]['text'])['items'][0]['state']=='completed'
    assert rpc('tools/call',{'name':'studio_run','arguments':body|{'mode':'research'}})['error']['code']==-32602

import pytest

@pytest.mark.e2e
def test_web_studio_browser(browser_server,auth,prod_store,monkeypatch):
    import os
    from playwright.sync_api import sync_playwright,expect
    approval(monkeypatch);seed(prod_store);monkeypatch.setattr(acquisition,'fetch',fake_fetch([]))
    with sync_playwright() as pw:
        opts={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'):opts['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**opts);page=browser.new_page()
        page.goto(browser_server)
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner',sub='operator'))
        page.get_by_role('button',name='Connect',exact=True).click()
        page.get_by_role('button',name='Research Studio').click()
        page.get_by_label('Mode',exact=True).select_option('web')
        page.get_by_label('Company limit').fill('1')
        page.get_by_role('button',name='Research public websites').click()
        expect(page.get_by_text('Research finished.',exact=False)).to_be_visible(timeout=15000)
        page.get_by_role('button',name='Accept as supplemental evidence').first.click()
        expect(page.get_by_text('Employees: 45 – 45 · Approved',exact=True)).to_be_visible()
        browser.close()


def test_explicit_technology_statement_only():
    facts,_=web.extract(b'<body><p>We use Microsoft Dynamics 365 Business Central.</p><p>Other firms use SAP Business One.</p><p>We sell Sage 200.</p></body>','https://example.org/','Synthetic')
    assert [(f['field'],f['value']) for f in facts]==[('erp_product','Microsoft Dynamics 365 Business Central')]
