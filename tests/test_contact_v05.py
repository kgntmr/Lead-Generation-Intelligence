import csv,io,json
from datetime import timedelta
import pytest,httpx
from fastapi.testclient import TestClient
from sqlalchemy import select,update
from lead_engine.store import claims
from lead_engine.demand import LeadRequest,submit,step
from lead_engine.contact_queue import register,request_wake,run_request,state
from lead_engine.contact_pages import parse_people
from lead_engine.contact_export import project_company,render_csv,FIELDS,fixed_line
from lead_engine.contact_review import accept
from lead_engine.production_store import source_policies,utcnow,lease,schedule
from lead_engine.komova_auth import Config,ORIGIN,UPSTREAM
from lead_engine.api import create_app

def fixture(store,seeded):
    company=seeded['a']
    with store.engine.begin() as c:
        store.claim(c,company,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},seeded['snap'],'registry',status='observed')
        store.claim(c,company,'mail_domain','example.org',seeded['snap'],'domain',status='accepted')
    body=LeadRequest(count=1,request_key='contact-benchmark-fixture',account_ids=[company],only_new=False)
    ident=submit(store,'synthetic-owner',body);step(store,'synthetic-owner',ident)
    manifest={'company_id':company,'source_id':'synthetic-prof-page','url':'https://example.org/team','approved_by':'synthetic-operator','licence':'fixture','purpose':'professional business contact research','expires_at':(utcnow()+timedelta(days=7)).isoformat(),'allowed_fields':['role','profile','email','phone'],'domain':'example.org','permission_ref':'synthetic terms and robots review','version':1}
    policy=register(store,manifest)
    request_wake(store,'synthetic-owner',ident)
    return company,ident,policy,body

def source_html():
    doc={'@context':'https://schema.org','@type':'Person','name':'Synthetic Contact','givenName':'Synthetic','familyName':'Contact','jobTitle':'CFO','worksFor':{'@type':'Organization','name':'Synthetic Industrial Foods Ltd'},'sameAs':'https://www.linkedin.com/in/synthetic-contact','email':'synthetic.contact@example.org','telephone':'+353 1 234 5678'}
    return ('<script type="application/ld+json">'+json.dumps(doc)+'</script>').encode()

def test_full_reviewed_contact_workflow(prod_store,seeded):
    store=prod_store;company,ident,policy,body=fixture(store,seeded)
    r=run_request(store,ident,fetcher=lambda *_:(source_html(),{}))
    assert r['state']=='completed' and r['candidate_observations']==1 and r['live_discovery'] is False
    assert run_request(store,ident,fetcher=lambda *_:pytest.fail('Unexpected replay'))['state']=='completed'
    with store.engine.connect() as c:
        pending=list(c.execute(select(claims).where(claims.c.object_id==company,claims.c.status=='pending')).mappings())
        assert len(pending)==4
        assert project_company(store,c,company,body,ident)[0]['contact_display_name']==''
    for field in ('works_at','professional_profile','professional_email_candidate','professional_phone'):
        accept(store,next(x['id'] for x in pending if x['predicate']==field),'synthetic-reviewer')
    with store.engine.connect() as c:
        row=project_company(store,c,company,body,ident)[0]
        assert row['contact_first_name']=='Synthetic' and row['contact_job_title']=='CFO'
        assert row['contact_linkedin_profile_url']=='https://www.linkedin.com/in/synthetic-contact'
        assert row['contact_email_address']=='synthetic.contact@example.org' and row['contact_email_address_status']=='not_checked'
        assert row['contact_phone_number']=='+35312345678'
        assert not row['company_phone_number']
        assert len(FIELDS)==57 and next(csv.reader(io.StringIO(render_csv([row]))))==FIELDS
        assert "'+35312345678" in render_csv([row])
    with store.engine.begin() as c:c.execute(update(source_policies).where(source_policies.c.id==policy).values(enabled=False))
    with store.engine.connect() as c:assert project_company(store,c,company,body,ident)[0]['contact_display_name']==''

def test_parser_and_phone_negative_controls():
    raw=source_html()
    assert parse_people(raw,'example.org','Other company',['finance.cfo'])==[]
    assert parse_people(raw.replace(b'CFO',b'Former CFO'),'example.org','Synthetic Industrial Foods Ltd',['finance.cfo'])==[]
    assert fixed_line('+353 87 123 4567') is None
    assert not fixed_line('not a number')
    assert "'=1+1" in render_csv([{'company_name':'=1+1'}])

def test_queue_scope_cancel(prod_store,seeded):
    store=prod_store;company,ident,policy,body=fixture(store,seeded)
    from lead_engine.contact_queue import enqueue,cancel
    assert enqueue(store,ident)==1
    with store.engine.begin() as c:
        assert schedule(c)==0
        assert lease(c) is None
    cancel(store,ident)
    assert state(store,ident)['state']=='cancelled'
    with pytest.raises(PermissionError):run_request(store,ident,fetcher=lambda *_:pytest.fail('Cancelled'))

def test_komova_shared_login_and_revocation(prod_store):
    active={'yes':True,'role':'admin'}
    def transport(req):
        assert str(req.url).startswith(UPSTREAM+'/auth/')
        if req.url.path=='/auth/login':return httpx.Response(200,json={'token':'x'*40,'mustChangePassword':False})
        if req.url.path=='/auth/me':
            assert req.headers['Authorization']=='Bearer '+'x'*40
            return httpx.Response(200 if active['yes'] else 401,json={'id':'synthetic-owner','role':active['role'],'mustChangePassword':False})
        return httpx.Response(200,json={})
    app=create_app(prod_store,komova_config=Config(frozenset({'synthetic-owner'})),komova_client=httpx.Client(transport=httpx.MockTransport(transport)))
    with TestClient(app,base_url=ORIGIN) as client:
        assert client.post('/auth/komova/login',json={'email':'user@example.org','password':'synthetic-test'}).status_code==403
        r=client.post('/auth/komova/login',headers={'Origin':ORIGIN},json={'email':'user@example.org','password':'synthetic-test'})
        assert r.status_code==200 and 'x'*40 not in r.text and 'HttpOnly' in r.headers['set-cookie']
        s=client.get('/auth/session');assert s.status_code==200
        assert client.post('/v1/lead-requests',json={'request_key':'synthetic-komova'}).status_code==403
        assert client.post('/v1/lead-requests',headers={'Origin':ORIGIN,'X-CSRF-Token':s.json()['csrf']},json={'request_key':'synthetic-komova'}).status_code==202
        active['yes']=False
        assert client.get('/v1/accounts').status_code==401

def test_private_wake_contract(prod_store,seeded):
    from lead_engine.contact_worker_api import create_app as worker
    from lead_engine.wake import signature
    import time
    _,ident,_,_=fixture(prod_store,seeded);secret='s'*40
    with TestClient(worker(prod_store,secret,lambda *_:(source_html(),{}))) as c:
        assert c.post('/internal/run',json={'request_id':ident}).status_code==403
        stamp=int(time.time())
        assert c.post('/internal/run',headers={'X-KW-Wake-Timestamp':str(stamp),'X-KW-Wake-Signature':signature(secret,'run',ident,stamp)},json={'request_id':ident}).status_code==202
        assert state(prod_store,ident)['candidate_observations']==1


def test_contact_page_inbox_outside_footer(prod_store, seeded):
    from lead_engine.contact_documents import contact_page_channels
    company, ident, _, body = fixture(prod_store, seeded)
    url = 'https://example.org/contact-us/'
    page = b'''<h1>Contact us</h1>
        <a href="mailto:Info@Example.org?subject=Query">Email</a>
        <a href="mailto:info@example.org">Email us</a>
        <a href="mailto:person@example.org">Director</a>
        <a href="mailto:info@example.org.other">Other</a>
        <template><a href="mailto:sales@example.org">Hidden</a></template>'''
    assert not contact_page_channels(page, url, 'example.org', False)
    assert not contact_page_channels(page, url, 'example.net', True)
    assert not contact_page_channels(page, url+'team', 'example.org', True)
    assert not contact_page_channels(b'<h1>Contact us</h1>', url, 'example.org', True)
    register(prod_store, {'company_id': company, 'source_id': 'synthetic-inbox',
        'url': url, 'approved_by': 'synthetic', 'licence': 'fixture',
        'purpose': 'professional business contact research',
        'expires_at': (utcnow()+timedelta(days=7)).isoformat(),
        'allowed_fields': ['company_channel'], 'domain': 'example.org',
        'permission_ref': 'synthetic source approval', 'version': 1})
    result = run_request(prod_store, ident, fetcher=lambda *_: (page, {}))
    assert result['state'] == 'completed'
    with prod_store.engine.connect() as c:
        pending = list(c.execute(select(claims).where(claims.c.subject_id==company,
            claims.c.predicate=='business_channel', claims.c.status=='pending')).mappings())
        assert sorted(json.loads(r['value_json'])['value'] for r in pending)==[url,'info@example.org']
        assert project_company(prod_store,c,company,body,ident)[0]['best_contact_channel']=='none'
    for row in pending:
        accept(prod_store,row['id'],'synthetic-reviewer')
    with prod_store.engine.connect() as c:
        lead = project_company(prod_store,c,company,body,ident)[0]
        assert lead['company_email_address']=='info@example.org'
        assert lead['company_contact_page_url']==url
        assert not lead['contact_email_address']


def test_decision_maker_filter_requires_qualified_person_and_individual_route(prod_store, seeded, auth):
    from datetime import date
    from lead_engine.contact_export import has_individual_route
    company, ident, _, _ = fixture(prod_store,seeded)
    app = create_app(prod_store,issuer=auth['issuer'],audience=auth['audience'],
                     public_key=auth['public_key'],contact_reader=prod_store)
    h={'Authorization':'Bearer '+auth['token']('owner',sub='synthetic-owner')}
    url='/v1/lead-requests/'+ident+'/contacts'
    with TestClient(app) as client:
        def filtered():
            return client.get(url+'?decision_makers_only=true',headers=h).json()['items']
        with prod_store.engine.begin() as c:
            prod_store.claim(c,company,'business_channel',dict(owner='company',kind='general_email',
                value='info@example.org',published=True),seeded['snap'],'footer',status='accepted')
        assert client.get(url,headers=h).json()['items'][0]['company_email_address']=='info@example.org'
        assert not filtered()
        run_request(prod_store,ident,fetcher=lambda *_:(source_html(),{}))
        with prod_store.engine.connect() as c:
            pending=dict(c.execute(select(claims.c.predicate,claims.c.id).where(
                claims.c.object_id==company,claims.c.status=='pending')).all())
        accept(prod_store,pending['works_at'],'reviewer')
        accept(prod_store,pending['professional_profile'],'reviewer')
        assert not filtered()
        with prod_store.engine.begin() as c:
            today=date.today().isoformat()
            prod_store.claim(c,company,'qualification_evidence',dict(country='IE',sector='manufacturing',
                turnover_eur=7000000,employees_min=50,employees_max=50,scope='legal_entity',
                employee_scope='legal_entity',period_end=today,headcount_date=today),
                seeded['snap'],'annual report',status='accepted')
        row,=filtered()
        assert row['contact_linkedin_profile_url'] and not row['contact_email_address']
        row['contact_linkedin_profile_url']=''
        assert not has_individual_route(row)
        row.update(contact_email_origin='published',contact_email_address='synthetic.contact@example.org')
        assert has_individual_route(row)
        row.update(contact_email_address_status='undeliverable')
        assert not has_individual_route(row)
        with prod_store.engine.begin() as c:prod_store.suppress(c,row['canonical_person_id'],'objection')
        assert not filtered()
