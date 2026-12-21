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
    payload={'request_key':'synthetic-activity-01','expected_version':3,'method':'email','outcome':'callback','contact_id':C,'note':'Synthetic callback','due_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()}
    assert client.post('/v1/sales/accounts/'+B+'/activity',headers=one,json=payload).status_code==404
    assert client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json={**payload,'contact_id':D}).status_code==409
    good=client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json=payload);assert good.status_code==200,good.text
    assert client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json=payload).json()['replayed']
    assert client.post('/v1/sales/accounts/'+A+'/activity',headers=one,json={**payload,'note':'different'}).status_code==409
    due=client.get('/v1/sales/tasks',headers=one).json()['items'];assert len(due)==1
    assert client.get('/v1/sales/tasks',headers=two).json()['items']==[]
    task_payload={'request_key':'synthetic-complete-1','expected_version':4,'expected_task_version':1,'method':'email','outcome':'email_sent','contact_id':C,'note':'Sent the requested follow-up'}
    assert client.post('/v1/sales/tasks/'+due[0]['id']+'/complete',headers=two,json=task_payload).status_code==404
    assert client.post('/v1/sales/tasks/'+due[0]['id']+'/complete',headers=one,json={'expected_version':1}).status_code==422
    assert client.post('/v1/sales/tasks/'+due[0]['id']+'/complete',headers=one,json=task_payload).status_code==200
    assert client.post('/v1/sales/tasks/'+due[0]['id']+'/complete',headers=one,json=task_payload).json()['replayed']
    assert client.get('/v1/sales/overview',headers=h).json()['outcomes']['callback']==1
    assert client.post('/v1/sales/accounts/'+A+'/corrections',headers=one,json={'request_key':'synthetic-correction-1','expected_version':5,'contact_id':C,'note':'Role might need review'}).status_code==200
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
        page.locator('button[data-route=team]').click()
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
        expect(page.locator('button[data-route=team]')).to_have_count(0)
        page.locator('tr').filter(has_text='Synthetic Alpha Ltd').get_by_role('button',name='Open',exact=True).click()
        expect(page.get_by_role('link',name='synthetic.contact.one@example.org')).to_be_visible()
        assert page.evaluate('localStorage.length + sessionStorage.length')==0
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        if os.environ.get('CI'):page.screenshot(path=str(visuals/'sales-employee-mobile.png'),full_page=True)
        # No completion button until a meaningful note is supplied.
        page.get_by_role('button',name='Log email',exact=True).click()
        complete=page.get_by_role('button',name='Mark outreach as done',exact=True)
        expect(complete).to_be_disabled()
        page.get_by_label('Outcome',exact=True).select_option('callback')
        page.get_by_label('Follow-up / meeting date').fill((datetime.now()+timedelta(days=1)).strftime('%Y-%m-%dT%H:%M'))
        page.get_by_label('Business notes (required)',exact=True).fill('   ')
        expect(complete).to_be_disabled()
        page.get_by_label('Business notes (required)',exact=True).fill('Sent introduction and agreed a follow-up.')
        expect(complete).to_be_enabled()
        complete.click()
        expect(page.get_by_text('Outreach completed',exact=True)).to_be_visible()
        page.get_by_role('button',name='Complete',exact=True).last.click()
        finish=page.get_by_role('button',name='Complete follow-up',exact=True)
        expect(finish).to_be_disabled()
        page.get_by_label('Business notes (required)',exact=True).fill('Sent the requested follow-up email.')
        expect(finish).to_be_enabled()
        finish.click()
        expect(page.get_by_text('Follow-up completed',exact=True)).to_be_visible()
        page.get_by_role('button',name='Sign out').click()
        page.set_viewport_size({'width':1440,'height':1000})
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('owner'))
        page.get_by_role('button',name='Connect',exact=True).click()
        page.locator('button[data-route=activity]').click()
        expect(page.get_by_role('heading',name='Team activity',exact=True)).to_be_visible()
        expect(page.get_by_text('Sent the requested follow-up email.',exact=True)).to_be_visible()
        if os.environ.get('CI'):page.screenshot(path=str(visuals/'sales-team-activity.png'),full_page=True)
        card=page.locator('.activity-card').filter(has_text='Sent the requested follow-up email.')
        card.get_by_text('Leave feedback',exact=True).click()
        card.get_by_label('Feedback (required)').fill('Good work. Review for a reply tomorrow.')
        card.get_by_role('button',name='Send feedback').click()
        expect(page.get_by_text('Good work. Review for a reply tomorrow.',exact=True)).to_be_visible()
        page.get_by_role('button',name='Sign out').click()
        page.get_by_label('OIDC access token (memory only)').fill(auth['token']('sales',sub='sales-browser-rep'))
        page.get_by_role('button',name='Connect',exact=True).click()
        page.locator('button[data-route=activity]').click()
        expect(page.get_by_text('Good work. Review for a reply tomorrow.',exact=True)).to_be_visible()
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        if os.environ.get('CI'):page.screenshot(path=str(visuals/'sales-my-activity-mobile.png'),full_page=True)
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
        for sub in ('employee:postgres-one','employee:postgres-two'):
            c.execute(s.members.insert().values(subject=sub,label=sub,active=True,version=1,updated_at=now()))
            c.execute(s.credentials.insert().values(subject=sub,email=sub.split(':')[1]+'@example.org',password_hash=None,
                invite_digest=('1' if sub.endswith('one') else '2')*64,invite_expires='2099-01-01T00:00:00+00:00',generation=1,updated_at=now()))
        c.execute(update(s.accounts).where(s.accounts.c.id==A).values(approved=True,assignee='pg-rep-one'))
        c.execute(update(s.accounts).where(s.accounts.c.id==B).values(approved=True,assignee='pg-rep-two'))
        c.execute(update(s.contacts).values(approved=True))
        for ident,account,actor,contact in [('pg-event-one',A,'pg-rep-one',C),('pg-event-two',B,'pg-rep-two',D)]:
            c.execute(s.activities.insert().values(id=ident,account_id=account,actor=actor,kind='contact',outcome='email_sent',
                contact_id=contact,note='Synthetic completion note',at=now(),payload_hash=ident))
            c.execute(s.outreach.insert().values(activity_id=ident,method='email'))
            c.execute(s.feedback.insert().values(id='feedback-'+ident,activity_id=ident,author='pg-owner',note='Synthetic feedback',at=now()))
            c.execute(s.reads.insert().values(activity_id=ident,reviewer='pg-owner',at=now()))
        c.execute(s.graph_connections.insert().values(id='synthetic-graph-pg',version=1,source=P,target=Q,kind='collaborates_with',strength=2,provenance='Synthetic evidence',active=True,at=now()))
        for actor in ('pg-owner','pg-other-owner'):
            c.execute(s.studio_runs.insert().values(id=actor,actor=actor,request_key='synthetic',request_json='{}',provider='test',mode='benchmark',objective='qualification',sector='manufacturing',state='completed',created=now(),result_json='{}'))
            c.execute(s.studio_evidence.insert().values(id=actor,actor=actor,run_id=actor,company_id=A,graph_version=34,fact_json='{}',decision='approved',revision=1,reviewed_at=now()))

    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_sales_api'))
        # No context, no records.
        assert c.execute(select(s.graph_connections)).all()==[]
        assert c.execute(select(s.studio_runs)).all()==[]
        assert c.execute(select(s.studio_evidence)).all()==[]
        assert c.execute(select(s.accounts)).all()==[]
        assert c.execute(select(s.credentials)).all()==[]
        c.execute(text("SELECT set_config('kw.sales_subject','pg-rep-one',true),set_config('kw.sales_owner','0',true)"))
        assert c.execute(select(s.accounts.c.id)).scalars().all()==[A]
        assert c.execute(select(s.contacts.c.id)).scalars().all()==[C]
        assert c.execute(select(s.outreach.c.activity_id)).scalars().all()==['pg-event-one']
        assert c.execute(select(s.feedback.c.activity_id)).scalars().all()==['pg-event-one']
        assert c.execute(select(s.reads)).all()==[]
        assert c.execute(select(s.credentials)).all()==[]
        assert c.execute(select(s.graph_connections)).all()==[]
        assert c.execute(select(s.studio_runs)).all()==[]
        assert c.execute(select(s.studio_evidence)).all()==[]
        with pytest.raises(DBAPIError),c.begin_nested():
            c.execute(s.graph_connections.insert().values(id='forged-graph',version=1,source=P,target=Q,kind='referred_by',strength=1,provenance='Forged',active=True,at=now()))
        with pytest.raises(DBAPIError),c.begin_nested():
            c.execute(s.feedback.insert().values(id='forged',activity_id='pg-event-one',author='pg-rep-one',note='Forged owner feedback',at=now()))
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(update(s.outreach).values(method='call'))
        assert c.execute(update(s.accounts).where(s.accounts.c.id==B).values(stage='won')).rowcount==0
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(text('SELECT * FROM claims'))
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(update(s.contacts).where(s.contacts.c.id==C).values(value='tampered@example.org'))
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_sales_api'))
        c.execute(text("SELECT set_config('kw.sales_subject','pg-owner',true),set_config('kw.sales_owner','1',true)"))
        assert set(c.execute(select(s.contacts.c.id)).scalars())=={C,D}
        assert set(c.execute(select(s.outreach.c.activity_id)).scalars())=={'pg-event-one','pg-event-two'}
        assert set(c.execute(select(s.reads.c.activity_id)).scalars())=={'pg-event-one','pg-event-two'}
        assert len(c.execute(select(s.credentials)).all())==2
        assert c.execute(select(s.graph_connections.c.id)).scalar_one()=='synthetic-graph-pg'
        assert c.execute(select(s.studio_runs.c.id)).scalars().all()==['pg-owner']
        assert c.execute(select(s.studio_evidence.c.id)).scalars().all()==['pg-owner']
        assert c.execute(update(s.studio_evidence).where(s.studio_evidence.c.id=='pg-other-owner').values(decision='rejected')).rowcount==0
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(s.studio_evidence.delete())
        assert c.execute(update(s.studio_runs).where(s.studio_runs.c.id=='pg-other-owner').values(state='failed')).rowcount==0
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(s.studio_runs.delete())

        from lead_engine.sales_graph import graph,GraphQuery
        projection=graph(c,{'sub':'pg-owner','roles':['owner']},GraphQuery(focus=P,hops=2))
        assert {e['kind'] for e in projection['edges']} >= {'works_at','assigned_to','contacted_by','collaborates_with'}
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(update(s.graph_connections).values(strength=5))
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(s.graph_connections.delete())
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_sales_api'))
        c.execute(text("SELECT set_config('kw.sales_owner','0',true),set_config('kw.sales_auth_email','postgres-one@example.org',true)"))
        assert c.execute(select(s.credentials.c.subject)).scalars().all()==['employee:postgres-one']
        assert c.execute(update(s.credentials).values(password_hash='forged')).rowcount==0
        c.execute(text("SELECT set_config('kw.sales_auth_email','',true),set_config('kw.sales_auth_invite',:token,true)"),{'token':'2'*64})
        assert c.execute(select(s.credentials.c.subject)).scalars().all()==['employee:postgres-two']
        c.execute(text("SELECT set_config('kw.sales_auth_subject','employee:postgres-two',true)"))
        assert c.execute(update(s.credentials).where(s.credentials.c.subject=='employee:postgres-two').values(invite_digest=None)).rowcount==1
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(s.credentials.delete())
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_api'))
        assert c.execute(select(s.members.c.active).where(s.members.c.subject=='pg-rep-one')).scalar_one()
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(select(s.contacts))
        from lead_engine import market_research_store as research
        for table_ in s.ACTIVITY_TABLES + s.AUTH_TABLES + s.GRAPH_TABLES + s.STUDIO_TABLES + research.TABLES:
            with pytest.raises(DBAPIError),c.begin_nested():c.execute(select(table_))
    # A full graph is a different visibility projection, not a second sales dataset.
    from test_sales_drive_sync import full_sample,P as RP
    from lead_engine.market_research_import import parse,write,sha
    data=full_sample();snap=parse('kli-market-v34-'+sha(data)+'.zip',data)
    with store.engine.begin() as c:write(c,snap,34,sha(data))
    try:
        with store.engine.begin() as c:
            c.execute(text('SET LOCAL ROLE kw_sales_api'))
            c.execute(text("SELECT set_config('kw.sales_owner','0',true)"))
            for table_ in research.READ_TABLES:assert c.execute(select(table_)).all()==[]
            c.execute(text("SELECT set_config('kw.sales_owner','1',true)"))
            assert len(c.execute(select(research.nodes)).all())==3
            assert graph(c,{'sub':'pg-owner','roles':['owner']},GraphQuery(focus=RP,hops=1))['research_version']==34
            with pytest.raises(DBAPIError),c.begin_nested():c.execute(select(research.archives))
            with pytest.raises(DBAPIError),c.begin_nested():c.execute(update(research.nodes).values(label='Forged'))
    finally:
        with store.engine.begin() as c:
            for t in (research.claims,research.nodes,research.archives,research.versions):
                c.execute(t.delete().where(t.c.version==34))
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

def test_outreach_completion_owner_feed_and_feedback(app,auth,prod_store):
    rows,pts=snapshot(prod_store)
    phone='sales_contact:'+'7'*32
    mobile=dict(pts[C],id=phone,channel='mobile',value='+12025550143')
    mobile['fingerprint']=digest({k:v for k,v in mobile.items() if k!='fingerprint'})
    pts[phone]=mobile
    apply(prod_store,2,digest(['synthetic',2]),rows,pts,set())
    c=TestClient(app);h=headers(auth);one=headers(auth,'sales','rep-one');two=headers(auth,'sales','rep-two')
    enroll(c,h,'rep-one');enroll(c,h,'rep-two')
    before=c.get('/v1/sales/accounts/'+A,headers=h).json()['version']
    assert c.post('/v1/sales/accounts/'+A+'/review',headers=h,json={
        'approved':True,'contact_ids':[C,phone],'confirmed_fit_and_business_use':True,
        'reason':'Synthetic review','expected_version':before}).status_code==200
    # Read the current version after review.
    version=c.get('/v1/sales/accounts/'+A,headers=h).json()['version']
    assert assign(c,h,A,'rep-one',version).status_code==200
    version=c.get('/v1/sales/accounts/'+A,headers=h).json()['version']
    base={'request_key':'mandatory-call-001','expected_version':version,'method':'call','outcome':'not_reached','contact_id':phone}
    path='/v1/sales/accounts/'+A+'/activity'
    for invalid in ({}, {'note':'   '},{'note':'done'},{'note':'---'}):
        assert c.post(path,headers=one,json={**base,**invalid}).status_code==422
    assert c.post(path,headers=one,json={**base,'note':'No answer','contact_id':C}).status_code==409
    assert c.post(path,headers=one,json={**base,'note':'No answer','outcome':'email_sent'}).status_code==409
    assert c.get('/v1/sales/activity',headers=h).json()['items']==[]
    event=c.post(path,headers=one,json={**base,'note':'No answer at reception'});assert event.status_code==200,event.text
    result=event.json();assert result['state']=='done'
    eid=result['id'];version=result['version']
    replay=c.post(path,headers=one,json={**base,'note':'No answer at reception'})
    assert replay.json()['replayed']
    email={**base,'request_key':'mandatory-email-001','expected_version':version,'method':'email','outcome':'email_sent','contact_id':C,'note':'Sent the requested service introduction'}
    r=c.post(path,headers=one,json=email);assert r.status_code==200,r.text
    emailid=r.json()['id'];version=r.json()['version']
    feed=c.get('/v1/sales/activity?period=24h',headers=h).json()
    assert feed['unread']==2 and feed['metrics']['calls']==feed['metrics']['emails']==1
    assert {x['id'] for x in feed['items']}=={eid,emailid}
    item=next(x for x in feed['items'] if x['id']==eid)
    assert item['employee']=='rep-one' and item['contact_name']=='Synthetic Contact One'
    assert item['method']=='call' and item['status']=='done' and item['note']=='No answer at reception'
    assert len(c.get('/v1/sales/activity?method=email&employee=rep-one',headers=h).json()['items'])==1
    assert c.get('/v1/sales/activity',headers=two).json()['items']==[]
    assert c.get('/v1/sales/activity?employee=rep-one',headers=two).status_code==403
    assert c.post('/v1/sales/activity/'+eid+'/read',headers=one,json={}).status_code==403
    feedback={'request_key':'feedback-on-call-001','note':'Please try again tomorrow morning.'}
    assert c.post('/v1/sales/activity/'+eid+'/feedback',headers=two,json=feedback).status_code==403
    assert c.post('/v1/sales/activity/'+eid+'/feedback',headers=h,json=feedback).status_code==200
    assert c.post('/v1/sales/activity/'+eid+'/feedback',headers=h,json=feedback).json()['replayed']
    assert c.post('/v1/sales/activity/'+eid+'/feedback',headers=h,json={**feedback,'note':'Different feedback'}).status_code==409
    assert c.get('/v1/sales/activity?unread=true',headers=h).json()['unread']==1
    my=c.get('/v1/sales/activity',headers=one).json()
    assert my['metrics']['calls']==my['metrics']['emails']==1
    assert next(x for x in my['items'] if x['id']==eid)['feedback'][0]['note']==feedback['note']
    assert c.post('/v1/sales/activity/'+emailid+'/read',headers=h,json={}).status_code==200
    assert c.get('/v1/sales/activity?unread=true',headers=h).json()['items']==[]
    # A legitimate do-not-contact completion remains visible to management
    # after the account is suppressed, without allowing additional outreach.
    blocked=c.post(path,headers=one,json={**base,'request_key':'mandatory-call-002','expected_version':version,
        'outcome':'do_not_contact','note':'Requested no further contact'})
    assert blocked.status_code==200,blocked.text
    assert c.get('/v1/sales/accounts/'+A,headers=one).status_code==404
    assert c.get('/v1/sales/activity',headers=h).json()['metrics']['calls']==2
    assert c.get('/v1/sales/activity?method=call',headers=h).json()['items'][0]['status']=='done'
    assert c.get('/v1/sales/activity',headers=two).json()['items']==[]

def test_historical_activity_not_misclassified_as_completed_outreach(app,auth,prod_store):
    snapshot(prod_store);c=TestClient(app);h=headers(auth)
    with prod_store.engine.begin() as conn:
        conn.execute(s.activities.insert().values(id='historic',account_id=A,actor='prior-user',kind='contact',outcome='connected',
            contact_id=C,note='',at=now(),payload_hash='historic'))
    result=c.get('/v1/sales/activity',headers=h).json()
    assert result['metrics']['calls']==result['metrics']['emails']==0
    assert result['items'][0]['status']=='recorded' and result['items'][0]['method']=='legacy'
