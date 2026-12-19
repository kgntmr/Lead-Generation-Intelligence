"""Synthetic-only sales workspace contracts, privacy and replay gates."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import sqlite3
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update, text
from lead_engine import sales_store as s
from lead_engine.sales_import import portable, apply
from lead_engine.store import digest, key, now

A='research_company:'+'1'*32
B='research_company:'+'2'*32
P='research_person:'+'3'*32
Q='research_person:'+'4'*32
C='sales_contact:'+'5'*32
D='sales_contact:'+'6'*32

def snapshot(store,version=1):
    rows={}
    pts={}
    proof={'source':'https://example.org/team','checked':date.today().isoformat(),'period':'Synthetic fixture','basis':'observed','caveat':'Synthetic only'}
    for cid,person,account,name in [(C,P,A,'Synthetic Contact One'),(D,Q,B,'Synthetic Contact Two')]:
        row={'id':cid,'account_id':account,'person_id':person,'name':name,'title':'Finance Director','channel':'email','value':f'{name.lower().replace(" ",".")}@example.org',
            'evidence_json':json.dumps({'contact':proof,'role':proof}), 'expires_on':(date.today()+timedelta(days=15)).isoformat()}
        row['fingerprint']=digest(row);pts[cid]=row
    for ident,label in [(A,'Synthetic Alpha Ltd'),(B,'Synthetic Beta Ltd')]:
        profile={'classification':{'industries':['Manufacturing'],'subindustry':'Machinery','employees':[20,50],'revenue_eur':[5000000,20000000]},'facts':[]}
        rows[ident]={'id':ident,'label':label,'profile_json':json.dumps(profile),'fingerprint':digest(profile)}
    apply(store,version,digest(['synthetic',version]),rows,pts,set())
    return rows,pts

def headers(auth,role='owner',sub='operator'):
    return {'Authorization':'Bearer '+auth['token'](role,sub=sub)}
def enroll(client,h,subject):
    assert client.post('/v1/sales/team',headers=h,json={'subject':subject,'label':subject,'active':True,'expected_version':0}).status_code==200
def approve(client,h,a,c,v=1):
    return client.post(f'/v1/sales/accounts/{a}/review',headers=h,json={'approved':True,'contact_ids':[c],'confirmed_fit_and_business_use':True,'reason':'Synthetic review','expected_version':v})
def assign(client,h,a,who,v=2):
    return client.post(f'/v1/sales/accounts/{a}/assign',headers=h,json={'subject':who,'priority':1,'expected_version':v})

def test_sales_end_to_end_and_foreign_isolation(app,auth,prod_store):
    snapshot(prod_store);client=TestClient(app)
    h=headers(auth);one=headers(auth,'sales','rep-one');two=headers(auth,'sales','rep-two')
    assert client.get('/v1/sales/accounts').status_code==401
    assert client.get('/v1/sales/session',headers=h).json()['role']=='owner'
    assert client.get('/v1/sales/accounts',headers=one).status_code==403
    enroll(client,h,'rep-one');enroll(client,h,'rep-two')
    assert client.get('/v1/sales/session',headers=one).json()['role']=='sales_rep'
    # Existing broad research/contacts paths no longer work for a representative.
    for p in ['/v1/accounts','/v1/accounts/x/graph','/v1/titles','/v1/lead-requests','/v1/sources','/v1/watchlists','/v1/sales/team','/v1/sales/people','/v1/sales/export','/v1/sales/corrections']:
        assert client.get(p,headers=one).status_code==403,p
    assert client.post('/v1/search',headers=one,json={'query':'Synthetic'}).status_code==403
    assert assign(client,h,A,'rep-one',1).status_code==409
    assert approve(client,h,A,D).status_code==409
    assert approve(client,h,A,C).status_code==200
    assert approve(client,h,B,D).status_code==200
    assert assign(client,h,A,'rep-one').status_code==200
    assert assign(client,h,B,'rep-two').status_code==200
    assert [r['id'] for r in client.get('/v1/sales/accounts',headers=one).json()['items']]==[A]
    assert client.get('/v1/sales/accounts?q=Beta',headers=one).json()['items']==[]
    assert client.get('/v1/sales/accounts/'+B,headers=one).status_code==404
    assert client.get('/v1/sales/accounts/'+A,headers=two).status_code==404
    account=client.get('/v1/sales/accounts/'+A,headers=one).json()
    assert account['contacts'][0]['id']==C and account['version']==3
    assert client.post('/v1/sales/accounts/'+A+'/assign',headers=one,json={'subject':'rep-two','expected_version':3}).status_code==403
    payload={'request_key':'synthetic-activity-01','expected_version':3,'outcome':'callback','contact_id':C,'note':'Synthetic callback','due_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()}
    assert client.post('/v1/sales/accounts/'+B+'/activity',headers=one,json=payload).status_code==404
    assert client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json={**payload,'contact_id':D}).status_code==409
    good=client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json=payload);assert good.status_code==200,good.text
    assert client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json=payload).json()['replayed']
    assert client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json={**payload,'note':'different'}).status_code==409
    due=client.get('/v1/sales/tasks',headers=one).json()['items'];assert len(due)==1
    assert client.get('/v1/sales/tasks',headers=two).json()['items']==[]
    assert client.post('/v1/sales/tasks/'+due[0]['id']+'/complete',headers=two,json={'expected_version':1}).status_code==404
    assert client.post('/v1/sales/tasks/'+due[0]['id']+'/complete',headers=one,json={'expected_version':1}).status_code==200
    assert client.get('/v1/sales/overview',headers=h).json()['outcomes']['callback']==1
    assert client.post('/v1/sales/accounts/'+A+'/corrections',headers=one,json={'request_key':'synthetic-correction-1','expected_version':4,'contact_id':C,'note':'Role might need review'}).status_code==200
    corr=client.get('/v1/sales/corrections',headers=h).json()['items'];assert len(corr)==1
    assert client.post('/v1/sales/corrections/'+corr[0]['id']+'/review',headers=h,json={'decision':'block_contact','reason':'Synthetic block'}).status_code==200
    assert client.get('/v1/sales/accounts/'+A,headers=one).json()['contacts']==[]
    assert 'synthetic.contact.one@example.org' not in client.get('/v1/sales/export',headers=h).text
    assert 'synthetic.contact.two@example.org' in client.get('/v1/sales/export',headers=h).text
    assert client.post('/v1/sales/team',headers=h,json={'subject':'rep-one','label':'Rep one','active':False,'expected_version':1}).status_code==200
    assert client.get('/v1/sales/accounts',headers=one).status_code==403
    assert client.get('/v1/accounts',headers=one).status_code==403  # no fallback

def test_full_import_replay_freshness_and_suppression(app,auth,prod_store):
    rows,pts=snapshot(prod_store);c=TestClient(app);h=headers(auth)
    enroll(c,h,'rep-one');assert approve(c,h,A,C).status_code==200;assert assign(c,h,A,'rep-one').status_code==200
    assert apply(prod_store,1,digest(['synthetic',1]),rows,pts,set())['state']=='already_imported'
    with pytest.raises(ValueError):apply(prod_store,1,'a'*64,rows,pts,set())
    with prod_store.engine.begin() as conn:conn.execute(update(s.imports).values(reconciled_at='2000-01-01T00:00:00+00:00'))
    assert c.get('/v1/sales/accounts/'+A,headers=headers(auth,'sales','rep-one')).json()['contacts']==[]
    # Same approved snapshot can refresh suppression attestation; a graph block
    # is monotonic across import versions and never resurrects a contact.
    apply(prod_store,1,digest(['synthetic',1]),rows,pts,{P})
    assert c.get('/v1/sales/accounts/'+A,headers=h).json()['contacts']==[]
    apply(prod_store,2,digest(['synthetic',2]),rows,pts,set())
    assert c.get('/v1/sales/accounts/'+A,headers=h).json()['contacts']==[]
    assert c.get('/v1/sales/accounts/'+A,headers=h).json()['assignee']=='rep-one'
    assert c.get('/v1/sales/overview',headers=h).json()['import']['version']==2

def make_archive(path):
    today=date.today().isoformat();expiry=(date.today()+timedelta(days=20)).isoformat()
    conn=sqlite3.connect(':memory:')
    conn.executescript('''PRAGMA application_id=1263290673;
    CREATE TABLE entities(id TEXT PRIMARY KEY,kind TEXT,label TEXT);
    CREATE TABLE claims(id TEXT PRIMARY KEY,subject_id TEXT,object_id TEXT,predicate TEXT,value_json TEXT,locator TEXT,status TEXT);
    CREATE TABLE suppressions(entity_id TEXT PRIMARY KEY);
    CREATE TABLE market_segments(company TEXT,revision INTEGER,data TEXT);''')
    conn.execute('PRAGMA application_id=0x4B4C4931')
    conn.executemany('INSERT INTO entities VALUES(?,?,?)',[(A,'research_company','Synthetic Alpha Ltd'),(P,'research_person','Synthetic Person'),(Q,'research_person','Other Synthetic')])
    conn.execute('INSERT INTO market_segments VALUES(?,?,?)',(A,1,json.dumps({'industries':['Manufacturing'],'subindustry':'Machinery','checked':today,'sources':['https://example.org/about']})))
    def claim(i,sub,pred,val,basis='observed',caveat='',obj=A):
        payload={'reported':val,'checked':today,'as_of':'Synthetic','basis':basis,'review_due':expiry,'caveat':caveat}
        conn.execute('INSERT INTO claims VALUES(?,?,?,?,?,?,?)',(i,sub,obj,pred,json.dumps(payload),'https://example.org/team','pending'))
    claim('r',P,'candidate_role','Finance Director');claim('r2',Q,'candidate_role','CEO')
    claim('good',P,'reported_work_email','synthetic@example.org')
    claim('pred',P,'predicted_work_email','guessed@example.org','predicted')
    claim('historical',P,'reported_work_email','old@example.org','historical')
    claim('shared',P,'reported_work_email','shared@example.org',caveat='Shared departmental number')
    claim('generic',P,'reported_work_email','info@example.org')
    claim('suppressed',Q,'reported_work_email','suppressed@example.org')
    conn.execute('INSERT INTO suppressions VALUES(?)',(Q,))
    data=conn.serialize();conn.close()
    with zipfile.ZipFile(path,'w') as z:z.writestr('market.sqlite',data);z.writestr('SHA256',hashlib.sha256(data).hexdigest())
def test_portable_import_excludes_nonpublished_and_suppressed(tmp_path):
    p=tmp_path/'sample.zip';make_archive(p)
    sha,a,c,b=portable(p)
    assert len(sha)==64 and set(a)=={A} and b=={Q}
    assert [v['value'] for v in c.values()]==['synthetic@example.org']
    with zipfile.ZipFile(p,'a') as z:z.writestr('unexpected.exe',b'no')
    with pytest.raises(ValueError):portable(p)

@pytest.mark.e2e
def test_sales_browser_owner_and_employee(browser_server,auth,prod_store):
    from playwright.sync_api import sync_playwright,expect
    import os
    snapshot(prod_store)
    with sync_playwright() as pw:
        opts={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('CHROMIUM_PATH'):opts['executable_path']=os.environ['CHROMIUM_PATH']
        browser=pw.chromium.launch(**opts)
        page=browser.new_page(viewport={'width':1440,'height':1000})
        page.goto(browser_server)
        from pathlib import Path
        visuals=Path('browser-visuals')
        if os.environ.get('CI'):
            visuals.mkdir(exist_ok=True)
            expect(page.get_by_role('heading',name='Welcome back.')).to_be_visible()
            page.screenshot(path=str(visuals/'sales-login.png'))
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'))
        page.get_by_role('button',name='Connect',exact=True).click()
        expect(page.get_by_role('heading',name='Sales overview')).to_be_visible()
        if os.environ.get('CI'):page.screenshot(path=str(visuals/'sales-owner.png'),full_page=True)
        page.get_by_role('button',name='Team',exact=False).click()
        page.get_by_label('Existing identity subject').fill('sales-browser-rep')
        page.get_by_label('Display name').fill('Synthetic Rep')
        page.get_by_role('button',name='Enable sales access').click()
        expect(page.get_by_text('Synthetic Rep',exact=True)).to_be_visible()
        page.get_by_role('button',name='Review & assign',exact=False).click()
        expect(page.get_by_text('Synthetic Alpha Ltd',exact=True)).to_be_visible()
        page.locator('tr').filter(has_text='Synthetic Alpha Ltd').get_by_role('button',name='Open',exact=True).click()
        expect(page.get_by_role('heading',name='Synthetic Alpha Ltd')).to_be_visible()
        page.get_by_label('Approve this named contact').check()
        page.get_by_label('I confirm company fit',exact=False).check()
        page.get_by_label('Review reason').fill('Synthetic approval')
        page.get_by_role('button',name='Approve selected contacts').click()
        expect(page.get_by_text('Approved for sales',exact=True)).to_be_visible()
        page.get_by_label('Representative',exact=True).select_option('sales-browser-rep')
        page.get_by_role('button',name='Save assignment').click()
        expect(page.get_by_text('Assignment saved',exact=True)).to_be_visible()
        page.get_by_role('button',name='Sign out').click()
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('sales',sub='sales-browser-rep'))
        page.get_by_role('button',name='Connect',exact=True).click()
        expect(page.get_by_role('heading',name='Today',exact=True)).to_be_visible()
        expect(page.get_by_text('Synthetic Alpha Ltd',exact=True)).to_be_visible()
        expect(page.get_by_text('Synthetic Beta Ltd',exact=True)).to_have_count(0)
        expect(page.get_by_role('button',name='Team',exact=False)).to_have_count(0)
        page.locator('tr').filter(has_text='Synthetic Alpha Ltd').get_by_role('button',name='Open',exact=True).click()
        expect(page.get_by_role('link',name='synthetic.contact.one@example.org')).to_be_visible()
        assert page.evaluate('localStorage.length + sessionStorage.length')==0
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        if os.environ.get('CI'):page.screenshot(path=str(visuals/'sales-employee-mobile.png'),full_page=True)
        browser.close()

@pytest.mark.postgres
def test_sales_postgres_rls_and_core_boundary(monkeypatch):
    import os
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError
    from lead_engine.store import Store
    from lead_engine.sales_policies import apply as policies
    url=os.environ.get('KW_TEST_POSTGRES_URL')
    if not url:
        if os.environ.get('KW_REQUIRE_POSTGRES')=='1':pytest.fail('PostgreSQL required')
        pytest.skip('PostgreSQL unavailable')
    monkeypatch.setenv('KW_DATABASE_URL',url)
    command.upgrade(Config('alembic.ini'),'head')
    store=Store(url,create_schema=False)
    snapshot(store)
    with store.engine.begin() as c:
        policies(c)
        for sub in ('pg-rep-one','pg-rep-two'):
            c.execute(s.members.insert().values(subject=sub,label=sub,active=True,version=1,updated_at=now()))
        c.execute(update(s.accounts).where(s.accounts.c.id==A).values(approved=True,assignee='pg-rep-one'))
        c.execute(update(s.accounts).where(s.accounts.c.id==B).values(approved=True,assignee='pg-rep-two'))
        c.execute(update(s.contacts).values(approved=True))
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_sales_api'))
        # No context, no records.
        assert c.execute(select(s.accounts)).all()==[]
        c.execute(text("SELECT set_config('kw.sales_subject','pg-rep-one',true),set_config('kw.sales_owner','0',true)"))
        assert c.execute(select(s.accounts.c.id)).scalars().all()==[A]
        assert c.execute(select(s.contacts.c.id)).scalars().all()==[C]
        assert c.execute(update(s.accounts).where(s.accounts.c.id==B).values(stage='won')).rowcount==0
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(text('SELECT * FROM claims'))
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(update(s.contacts).where(s.contacts.c.id==C).values(value='tampered@example.org'))
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_sales_api'))
        c.execute(text("SELECT set_config('kw.sales_subject','pg-owner',true),set_config('kw.sales_owner','1',true)"))
        assert set(c.execute(select(s.contacts.c.id)).scalars())=={C,D}
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_api'))
        assert c.execute(select(s.members.c.active).where(s.members.c.subject=='pg-rep-one')).scalar_one()
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(select(s.contacts))
    store.engine.dispose()

def test_sales_only_preserves_login_but_blocks_legacy_integration(prod_store,monkeypatch):
    import httpx
    from lead_engine.api import create_app
    from lead_engine.komova_auth import Config,ORIGIN,UPSTREAM
    monkeypatch.setenv('KW_SALES_WORKSPACE_ONLY','1')
    # Deliberately conflicting old flags cannot re-open research or MCP.
    monkeypatch.setenv('KW_MCP_ENABLED','1')
    monkeypatch.setenv('KW_KOMOVA_CHAT_MCP_ENABLED','1')
    profiles={'synthetic-owner-auth-token':('owner','admin'),'synthetic-employee-auth-token':('employee','member')}
    calls=[]
    def upstream(req):
        calls.append(str(req.url))
        if str(req.url)==UPSTREAM+'/auth/login':
            who=json.loads(req.content)['email'].split('@')[0]
            return httpx.Response(200,json={'token':'synthetic-'+who+'-auth-token','mustChangePassword':False})
        if str(req.url)==UPSTREAM+'/auth/me':
            who,role=profiles[req.headers['authorization'].removeprefix('Bearer ')]
            return httpx.Response(200,json={'id':who,'role':role,'mustChangePassword':False})
        return httpx.Response(200,json={})
    app=create_app(prod_store,komova_config=Config(frozenset(),'managed_roles',frozenset({'member'})),
        komova_client=httpx.Client(transport=httpx.MockTransport(upstream)))
    def login(client,who):
        assert client.post('/auth/komova/login',headers={'Origin':ORIGIN},json={'email':who+'@example.org','password':'synthetic'}).status_code==200
        csrf=client.get('/auth/session').json()['csrf']
        return {'Origin':ORIGIN,'X-CSRF-Token':csrf}
    with TestClient(app,base_url=ORIGIN) as admin, TestClient(app,base_url=ORIGIN) as rep:
        assert 'Sales Intelligence' in admin.get('/').text
        assert admin.get('/assets/sales.js').status_code==200
        assert admin.get('/v1/sales/overview').status_code==401
        h=login(admin,'owner');r=login(rep,'employee')
        assert admin.get('/v1/sales/session').json()['role']=='owner'
        assert admin.get('/v1/sales/overview').json()['accounts']==0
        assert rep.get('/v1/sales/session').status_code==403
        enroll(admin,h,'komova:employee')
        assert rep.get('/v1/sales/session').json()['role']=='sales_rep'
        assert rep.get('/v1/sales/accounts').json()['items']==[]
        for path in ('/research','/assets/index.html','/assets/app.js','/assets/style.css','/v1/accounts','/v1/lead-requests','/v1/sources','/mcp','/mcp/lead-requests/test/spreadsheet'):
            assert admin.get(path).status_code==404,path
            assert rep.get(path).status_code==404,path
        for path in ('/mcp','/auth/mcp-token','/v1/lead-requests','/v1/search'):
            assert admin.post(path,headers=h,json={}).status_code==404,path
        assert rep.post('/auth/logout',headers=r,json={}).status_code==200
        assert rep.get('/v1/sales/session').status_code==401
        assert UPSTREAM+'/auth/lead-mcp/me' not in calls
