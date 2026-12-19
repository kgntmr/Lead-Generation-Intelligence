from datetime import date
import pytest
from fastapi.testclient import TestClient
from lead_engine.demand import LeadRequest, submit, step, status, change
from lead_engine.titles import match_title, linkedin_reference

def add_company(store,c,snap,num,qualified=False):
    a=store.entity(c,'legal_entity','demand:'+str(num),'Synthetic Manufacturer '+str(num))
    store.claim(c,a,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},snap,'row '+str(num),status='observed')
    if qualified:
        today=date.today().isoformat()
        store.claim(c,a,'qualification_evidence',{'country':'IE','sector':'manufacturing','turnover_eur':6000000,'employees_min':40,'employees_max':40,'period_end':today,'headcount_date':today,'scope':'legal_entity','employee_scope':'legal_entity'},snap,'financial fixture',status='accepted')
    return a

def test_title_matching():
    assert match_title('CFO',['finance.cfo'])['match']=='equivalent'
    assert match_title('Group CFO',['finance.cfo'])['scope']=='group'
    assert not match_title('CFO',['finance.cfo'],'exact')
    assert match_title('Finance Director',['finance.cfo'],'related')['match']=='related'
    assert not match_title('Finance Director',['finance.cfo'])
    for title in ('Assistant to CFO','Former CFO','Deputy CFO','MD','CFO assistant'):
        assert match_title(title,['finance.cfo','exec.md'],'related') is None
    assert match_title('Financial Systems Lead',[],'exact',['Financial Systems Lead'])
    assert linkedin_reference('https://ie.linkedin.com/in/synthetic-123?trk=x')=='https://www.linkedin.com/in/synthetic-123'
    for url in ('https://linkedin.com.evil.example/in/x','http://linkedin.com/in/alex','https://linkedin.com/company/fake','https://linkedin.com@evil.example/in/alex'):
        assert linkedin_reference(url) is None

def test_checkpoint_qualification_fallback_suppression(prod_store):
    with prod_store.engine.begin() as c:
        prod_store.source(c,'demand','Synthetic','https://example.org',True)
        snap=prod_store.snapshot(c,'demand','a'*64)
        a=add_company(prod_store,c,snap,1,True);b=add_company(prod_store,c,snap,2)
        prod_store.claim(c,a,'business_channel',{'kind':'switchboard','value':'+35311234567','owner':'company','published':True},snap,'company contact page',status='accepted')
        prod_store.claim(c,a,'business_channel',{'kind':'switchboard','value':'+353871234567','owner':'company','published':True},snap,'mobile negative control',status='accepted')
        prod_store.claim(c,a,'business_channel',{'kind':'general_email','value':'person@example.org','owner':'person','published':True},snap,'private negative control',status='accepted')
    body=LeadRequest(count=2,request_key='synthetic-key-01')
    ident=submit(prod_store,'a',body)
    assert submit(prod_store,'a',body)==ident
    with pytest.raises(ValueError):submit(prod_store,'a',body.model_copy(update={'count':3}))
    with pytest.raises(KeyError):status(prod_store,'b',ident)
    change(prod_store,'a',ident,'cancel')
    step(prod_store,'a',ident)
    assert status(prod_store,'a',ident)['state']=='cancelled'
    change(prod_store,'a',ident,'resume');step(prod_store,'a',ident)
    result=status(prod_store,'a',ident)
    assert result['state']=='completed' and len(result['qualified'])==1 and len(result['provisional'])==1
    assert result['qualified'][0]['contacts'][0]['value']=='+35311234567'
    assert len(result['qualified'][0]['contacts'])==1
    assert result['live_discovery'] is False
    with prod_store.engine.begin() as c:prod_store.suppress(c,a,'objection')
    assert not status(prod_store,'a',ident)['qualified']
    new=submit(prod_store,'a',LeadRequest(count=2,request_key='synthetic-key-02'))
    step(prod_store,'a',new)
    assert not status(prod_store,'a',new)['provisional']

def test_request_api(app,auth,prod_store,seeded):
    with prod_store.engine.begin() as c:add_company(prod_store,c,seeded['snap'],20)
    client=TestClient(app);h=lambda **kw:{'Authorization':'Bearer '+auth['token'](**kw)}
    assert client.post('/v1/lead-requests',json={'request_key':'synthetic-api'}).status_code==401
    assert client.post('/v1/lead-requests',json={'request_key':'synthetic-api'},headers=h(role='auditor')).status_code==403
    r=client.post('/v1/lead-requests',json={'request_key':'synthetic-api','count':3},headers=h())
    assert r.status_code==202;ident=r.json()['id']
    assert client.get('/v1/lead-requests/'+ident,headers=h(sub='other')).status_code==404
    assert client.post('/v1/lead-requests/'+ident+'/advance',headers=h()).json()['state']=='completed'
    assert client.get('/v1/lead-requests/'+ident,headers=h()).json()['provisional']
    assert client.post('/v1/lead-requests',json={'request_key':'synthetic-api-2','count':101},headers=h()).status_code==422

@pytest.mark.e2e
def test_generate_leads_browser(browser_server,auth,seeded,prod_store):
    import os
    from playwright.sync_api import sync_playwright,expect
    with prod_store.engine.begin() as c:add_company(prod_store,c,seeded['snap'],42)
    with sync_playwright() as pw:
        opts={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'):opts['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**opts);page=browser.new_page();page.goto(browser_server+"/research")
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'))
        page.get_by_role('button',name='Connect',exact=True).click()
        expect(page.locator('#lead-titles option')).to_have_count(29)
        page.get_by_label('Number of companies').fill('2')
        page.get_by_role('button',name='Generate leads',exact=True).click()
        expect(page.locator('#lead-progress')).to_contain_text('completed')
        expect(page.locator('#lead-results')).to_contain_text('Synthetic Manufacturer 42')
        expect(page.locator('#lead-progress')).to_contain_text('0 / 2 qualified')
        request_id=page.locator('#restore-request').input_value()
        page.reload()
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'));page.get_by_role('button',name='Connect',exact=True).click()
        expect(page.locator('#lead-titles option')).to_have_count(29)
        page.get_by_label('Saved request ID').fill(request_id);page.get_by_role('button',name='Resume saved request').click()
        expect(page.locator('#lead-results')).to_contain_text('Synthetic Manufacturer 42')
        browser.close()

@pytest.mark.postgres
def test_postgres_demand_concurrent(monkeypatch):
    import os
    from concurrent.futures import ThreadPoolExecutor
    from alembic import command
    from alembic.config import Config
    from lead_engine.store import Store
    url=os.environ.get('KW_TEST_POSTGRES_URL')
    if not url:
        if os.environ.get('KW_REQUIRE_POSTGRES')=='1':pytest.fail('PostgreSQL required')
        pytest.skip('PostgreSQL unavailable')
    monkeypatch.setenv('KW_DATABASE_URL',url);command.upgrade(Config('alembic.ini'),'head')
    store=Store(url,create_schema=False)
    with store.engine.begin() as c:
        store.source(c,'demand-pg','Synthetic','https://example.org',True)
        snap=store.snapshot(c,'demand-pg','c'*64)
        add_company(store,c,snap,501,True)
    body=LeadRequest(count=1,request_key='concurrent-request',query='synthetic manufacturer 501')
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids=list(pool.map(lambda _:submit(store,'synthetic-concurrency',body),range(8)))
    assert len(set(ids))==1
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda _:step(store,'synthetic-concurrency',ids[0]),range(4)))
    r=status(store,'synthetic-concurrency',ids[0])
    assert len(r['qualified'])==1 and r['state']=='completed'
    store.engine.dispose()


def test_strict_scan_budget_reaches_reviewed_accounts(prod_store, seeded, monkeypatch):
    from lead_engine import demand
    monkeypatch.setattr(demand, 'MAX_SCANNED', 1)
    with prod_store.engine.begin() as c:
        for i in range(10):
            add_company(prod_store,c,seeded['snap'],i)
        target=add_company(prod_store,c,seeded['snap'],11,True)
        prod_store.claim(c,seeded['a'],'qualification_evidence',{},seeded['snap'],'pending')
    body=LeadRequest(count=1,request_key='strict-qualified',include_provisional=False)
    ident=submit(prod_store,'owner',body)
    step(prod_store,'owner',ident)
    result=status(prod_store,'owner',ident)
    assert result['scanned']==1
    assert [r['id'] for r in result['qualified']]==[target]
    assert not result['provisional']
    with prod_store.engine.begin() as c:
        prod_store.claim(c,target,'qualification_evidence',{},seeded['snap'],'conflict',status='accepted')
    assert not status(prod_store,'owner',ident)['qualified']
