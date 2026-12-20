"""Synthetic graph authorization, provenance, scope, revision and UI contracts."""
import os
from datetime import date
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from lead_engine import sales_store as s
from test_sales_workspace import snapshot,headers,enroll,approve,assign,A,B,P,Q,C,D


def test_graph_permissions_and_provenance(app,auth,prod_store):
    snapshot(prod_store);client=TestClient(app);h=headers(auth);rep=headers(auth,'sales','rep-one');enroll(client,h,'rep-one')
    for path,body in [('search',{'q':'Synthetic'}),('query',{}),('connection',{'source':P,'target':Q,'kind':'referred_by','provenance':'Synthetic evidence'}),('history',{'id':'fake'})]:
        assert client.post('/v1/sales/graph/'+path,json=body).status_code==401
        assert client.post('/v1/sales/graph/'+path,headers=rep,json=body).status_code==403
        assert client.post('/v1/sales/graph/'+path,headers=headers(auth,'researcher'),json=body).status_code==403
    r=client.post('/v1/sales/graph/query',headers=h,json={});assert r.status_code==200,r.text
    assert {e['kind'] for e in r.json()['edges']}=={'works_at'}
    assert {n['id'] for n in r.json()['nodes']}=={P,Q,A,B}
    assert '@example.org' not in r.text and 'value' not in r.text and 'evidence_json' not in r.text
    assert r.headers['cache-control']=='no-store'
    assert client.post('/v1/sales/graph/search',headers=h,json={'q':'Contact One'}).json()['items'][0]['id']==P
    assert client.post('/v1/sales/graph/search',headers=h,json={'q':'%'}).json()['items']==[]
    assert approve(client,h,A,C).status_code==200;assert assign(client,h,A,'rep-one').status_code==200
    r=client.post('/v1/sales/graph/query',headers=h,json={'focus':P,'hops':2}).json()
    assert {e['kind'] for e in r['edges']}=={'works_at','assigned_to'}
    assert 'rep-one' in [n['label'] for n in r['nodes']] and all(n['id']!='member:rep-one' for n in r['nodes'])
    assert client.post('/v1/sales/graph/query',headers=h,json={'focus':P,'hops':1,'companies':False}).json()['edges']==[]


def test_manual_revisions_and_suppression(app,auth,prod_store):
    snapshot(prod_store);client=TestClient(app);h=headers(auth)
    payload={'source':P,'target':Q,'kind':'collaborates_with','strength':3,'provenance':'Synthetic dated professional collaboration'}
    r=client.post('/v1/sales/graph/connection',headers=h,json=payload);assert r.status_code==200,r.text;ident=r.json()['id']
    g=client.post('/v1/sales/graph/query',headers=h,json={'focus':P,'hops':1,'companies':False}).json();assert len(g['edges'])==1 and not g['edges'][0]['directed']
    assert client.post('/v1/sales/graph/connection',headers=h,json={**payload,'source':Q,'target':P}).status_code==409
    assert client.post('/v1/sales/graph/connection',headers=h,json={**payload,'expected_version':1,'strength':4}).json()['version']==2
    hist=client.post('/v1/sales/graph/history',headers=h,json={'id':ident}).json()['items'];assert [r['version'] for r in hist]==[2,1]
    assert client.post('/v1/sales/graph/connection',headers=h,json={**payload,'target':'unknown'}).status_code==404
    assert client.post('/v1/sales/graph/connection',headers=h,json={**payload,'target':A}).status_code==404
    assert client.post('/v1/sales/graph/connection',headers=h,json={**payload,'expected_version':2,'active':False}).json()['version']==3
    assert not client.post('/v1/sales/graph/query',headers=h,json={'focus':P,'hops':1,'companies':False}).json()['edges']
    with prod_store.engine.begin() as c:c.execute(s.blocks.insert().values(id=Q,kind='graph_suppression',at=date.today().isoformat()))
    assert client.post('/v1/sales/graph/query',headers=h,json={'focus':Q,'hops':1}).status_code==404
    assert client.post('/v1/sales/graph/history',headers=h,json={'id':ident}).json()['items']==[]
    assert client.post('/v1/sales/graph/search',headers=h,json={'q':'Contact Two'}).json()['items']==[]
    with prod_store.engine.connect() as c:assert len(c.execute(select(s.graph_connections)).all())==3


@pytest.mark.e2e
def test_owner_graph_browser(browser_server,auth,prod_store):
    from playwright.sync_api import sync_playwright,expect
    snapshot(prod_store)
    with sync_playwright() as pw:
        opts={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'):opts['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**opts);page=browser.new_page(viewport={'width':1440,'height':900});errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(browser_server);page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'));page.get_by_role('button',name='Connect',exact=True).click()
        page.get_by_role('button',name='Knowledge graph').click()
        expect(page.locator('.kg-directory-item')).to_have_count(2)
        expect(page.locator('.kg-body')).to_be_hidden()
        expect(page.locator('.kg-intelligence')).not_to_have_attribute('open','')
        page.get_by_role('button',name='View market map').click()
        expect(page.locator('.kg-node.person')).to_have_count(2)
        expect(page.locator('.kg-inspector')).to_be_hidden()
        page.get_by_role('button',name='Back to browse').click()
        expect(page.locator('.kg-directory-item')).to_have_count(2)
        page.get_by_label('Search graph people or companies').fill('Contact One');page.locator('.kg-search-results button').first.click();expect(page.locator('.kg-node.person')).to_have_count(1)
        expect(page.locator('.kg-inspector')).to_contain_text('Synthetic Contact One')
        expect(page.locator('.kg-status')).to_contain_text('Direct connections')
        expect(page.get_by_role('button',name='Add connection')).to_be_hidden()
        page.get_by_text('More actions',exact=True).click()
        page.get_by_role('button',name='Add connection').click();page.get_by_label('Connection target').fill('Contact Two');page.locator('.kg-form-results button').first.click();page.get_by_label('Evidence / context').fill('Synthetic documented referral');page.get_by_role('button',name='Save connection').click();expect(page.locator('.kg-edge.manual')).to_have_count(1)
        page.locator('.kg-edge.manual').press('Enter');expect(page.locator('.kg-inspector')).to_contain_text('Synthetic documented referral');page.get_by_role('button',name='Edit connection').click();page.get_by_label('Evidence / context').fill('Synthetic revised referral');page.get_by_role('button',name='Save connection').click();expect(page.locator('.kg-edge.manual')).to_have_count(1)
        page.get_by_role('button',name='Zoom in').click()
        page.get_by_role('button',name='Show 2-hop connections').click()
        expect(page.locator('.kg-status')).to_contain_text('Connections within two hops')
        page.get_by_text('Map options',exact=True).click();page.get_by_role('button',name='Dark view').click();expect(page.locator('.kg-root')).to_have_attribute('data-theme','dark')
        page.get_by_role('button',name='Close details').click();expect(page.locator('.kg-inspector')).to_be_hidden()
        page.get_by_role('button',name='Back to browse').click();expect(page.locator('.kg-body')).to_be_hidden()
        page.get_by_label('Explore',exact=True).select_option('company');expect(page.locator('.kg-directory-item')).to_have_count(2)
        expect(page.locator('.kg-directory-header h2')).to_have_text('Companies')
        page.set_viewport_size({'width':390,'height':844})
        assert page.locator('.kg-directory').evaluate('(e)=>e.scrollWidth<=e.clientWidth+1')
        assert page.evaluate('localStorage.length + sessionStorage.length')==0
        page.get_by_role('button',name='Sign out').click();expect(page.locator('.kg-root')).to_have_count(0);assert not errors,errors
        browser.close()


def test_graph_pagination_and_duplicate_channels(app,auth,prod_store):
    from lead_engine.store import digest
    snapshot(prod_store)
    with prod_store.engine.begin() as c:
        row=dict(c.execute(select(s.contacts).where(s.contacts.c.id==C)).mappings().one());row.update(id='duplicate-channel',channel='mobile',value='SYNTHETIC');c.execute(s.contacts.insert().values(**row))
        for i in range(45):
            c.execute(s.contacts.insert().values(**{**row,'id':f'fixture-channel-{i}','person_id':f'fixture-person-{i}','name':f'Fixture Person {i:02}'}))
    client=TestClient(app);h=headers(auth)
    first=client.post('/v1/sales/graph/query',headers=h,json={'companies':False,'types':[]}).json();assert first['next']==40 and len(first['nodes'])==40
    second=client.post('/v1/sales/graph/query',headers=h,json={'companies':False,'types':[],'offset':40}).json();assert second['next'] is None and len(second['nodes'])==7
    assert len({n['id'] for n in first['nodes']+second['nodes']})==47
    focused=client.post('/v1/sales/graph/query',headers=h,json={'focus':P,'hops':1}).json();assert len([n for n in focused['nodes'] if n['id']==P])==1
    assert len([e for e in focused['edges'] if e['source']==P])==1


def test_full_research_graph_owner_scope(app,auth,prod_store):
    from test_sales_drive_sync import full_sample,A as RA,P as RP,Q as RQ
    from lead_engine.market_research_import import parse,write,sha
    from lead_engine import market_research_store as research
    b=full_sample();snap=parse('kli-market-v34-'+sha(b)+'.zip',b)
    with prod_store.engine.begin() as c:write(c,snap,34,sha(b))
    client=TestClient(app);h=headers(auth);enroll(client,h,'rep-one')
    q=client.post('/v1/sales/graph/query',headers=h,json={'focus':RP,'hops':1})
    assert q.status_code==200,q.text
    result=q.json()
    assert result['research_version']==34
    assert {n['id'] for n in result['nodes']}=={RA,RP,RQ}
    edge=next(e for e in result['edges'] if e['kind']=='co_director_with')
    assert edge['provenance']['status']=='pending' and not edge['directed']
    assert 'guessed@example.org' not in q.text and 'synthetic@example.org' not in q.text
    rep=headers(auth,'sales','rep-one')
    assert client.post('/v1/sales/graph/query',headers=rep,json={}).status_code==403
    for route,body in [('detail',{'id':RP}),('facets',{}),('path',{'source':RP,'target':RQ})]:
        assert client.post('/v1/sales/graph/'+route,headers=rep,json=body).status_code==403
        assert client.post('/v1/sales/graph/'+route,json=body).status_code==401
    assert client.post('/v1/sales/graph/facets',headers=h,json={}).json()['industries']==['Manufacturing']
    filtered=client.post('/v1/sales/graph/query',headers=h,json={'industry':'Manufacturing','seed_kind':'company','types':[]}).json()
    assert [n['id'] for n in filtered['nodes']]==[RA]
    assert client.post('/v1/sales/graph/query',headers=h,json={'industry':'Not present'}).json()['nodes']==[]
    assert client.post('/v1/sales/graph/query',headers=h,json={'min_employees':20,'seed_kind':'company'}).json()['nodes']==[]
    hypothesis=client.post('/v1/sales/graph/query',headers=h,json={'channel':'hypothesis','types':[]}).json()
    assert [n['id'] for n in hypothesis['nodes']]==[RP]
    detail=client.post('/v1/sales/graph/detail',headers=h,json={'id':RP})
    assert detail.status_code==200,detail.text
    assert detail.json()['hypotheses'][0]['address'] is None
    assert detail.json()['historical_contact_claims']==1
    assert detail.json()['roles'][0]['title']=='Finance Director'
    assert 'guessed@example.org' not in detail.text
    path=client.post('/v1/sales/graph/path',headers=h,json={'source':RP,'target':RQ}).json()
    assert path['found'] and path['edges'][0]['kind']=='co_director_with'
    with prod_store.engine.begin() as c:c.execute(s.blocks.insert().values(id=RQ,kind='graph_suppression',at=date.today().isoformat()))
    assert client.post('/v1/sales/graph/query',headers=h,json={'focus':RQ,'hops':1}).status_code==404
    assert client.post('/v1/sales/graph/detail',headers=h,json={'id':RQ}).status_code==404
    assert client.post('/v1/sales/graph/path',headers=h,json={'source':RP,'target':RQ}).status_code==404


@pytest.mark.e2e
def test_owner_graph_intelligence_browser(browser_server,auth,prod_store):
    from test_sales_drive_sync import full_sample,A as RA,P as RP
    from lead_engine.market_research_import import parse,write,sha
    from playwright.sync_api import sync_playwright,expect
    b=full_sample()
    with prod_store.engine.begin() as c:write(c,parse('kli-market-v34-'+sha(b)+'.zip',b),34,sha(b))
    with sync_playwright() as pw:
        opts={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'):opts['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**opts);page=browser.new_page(viewport={'width':1440,'height':900})
        page.goto(browser_server);page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'));page.get_by_role('button',name='Connect',exact=True).click()
        page.get_by_role('button',name='Knowledge graph').click()
        expect(page.locator('.kg-status')).to_contain_text('Research graph v34')
        page.get_by_text('Market intelligence filters',exact=True).click()
        page.get_by_label('Industry',exact=True).select_option('Manufacturing')
        page.get_by_role('button',name='Apply filters').click()
        expect(page.locator('.kg-intelligence')).not_to_have_attribute('open','')
        page.get_by_label('Explore',exact=True).select_option('company')
        expect(page.locator('.kg-directory-item')).to_have_count(1)
        page.locator('.kg-directory-item').first.click()
        expect(page.locator('[data-node="'+RA+'"]')).to_be_visible()
        expect(page.locator('.kg-inspector')).to_contain_text('Company intelligence')
        page.get_by_text('Map options',exact=True).click()
        page.get_by_label('Cluster layout',exact=True).select_option('industry')
        expect(page.locator('.kg-cluster-label').first).to_be_visible()
        page.get_by_role('button',name='Back to browse').click()
        page.get_by_text('Market intelligence filters',exact=False).click()
        page.get_by_role('button',name='Reset filters').click()
        expect(page.locator('.kg-body')).to_be_hidden()
        expect(page.locator('.kg-directory-item')).to_have_count(2)
        page.get_by_role('button',name='View market map').click()
        page.locator('[data-node="'+RP+'"]').press('Enter')
        expect(page.locator('.kg-inspector')).to_contain_text('Email hypotheses')
        expect(page.locator('.kg-inspector .kg-inspector-section').filter(has_text='Email hypotheses')).not_to_have_attribute('open','')
        page.get_by_text('Email hypotheses · unverified (1)',exact=True).click()
        expect(page.locator('.kg-inspector')).not_to_contain_text('guessed@example.org')
        browser.close()


def test_weak_hypotheses_require_exact_employer():
    from lead_engine.market_graph_inspector import hypothesis
    from test_sales_drive_sync import A as company,P as person
    row={'object_id':company,'subject_id':person}
    raw={'status':'inferred','locator':'https://example.org/staff'}
    value={'basis':'predicted','reported':{'address':'synthetic@example.org','tier':'P0.3C','status':'PREDICTED - NOT VERIFIED','domain_scope':'current_exact','identity_status':'probable','employer_id':company}}
    assert hypothesis(row,raw,value)['address']=='synthetic@example.org'
    value['reported']['employer_id']='other'
    assert hypothesis(row,raw,value)['address'] is None
