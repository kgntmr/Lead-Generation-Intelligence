import json, socket, hashlib
from datetime import timedelta
import pytest
from sqlalchemy import select,func,update
from fastapi.testclient import TestClient
from lead_engine.store import claims,entities,Store
from lead_engine.production_store import source_policies,jobs,quotas,schedule,lease,finish,utcnow,reserve_fetch
from lead_engine.acquisition import RuntimePolicy,checked_url,public_ips,parse,fetch,run_job
from lead_engine.worker import approve_source,tick
from lead_engine.intelligence import search,signals,identity_candidates
from lead_engine.provider import ControlledVerifier,record_controlled

@pytest.fixture
def approved(prod_store):
    runtime=RuntimePolicy(True,2)
    manifest={'source_id':'synthetic-feed','publisher':'Fixture','url':'https://example.org/feed','adapter':'structured_company','version':1,'approved_by':'test-owner','licence':'synthetic','purpose':'company discovery','allowed_fields':['company_name'],'expires_at':(utcnow()+timedelta(days=1)).isoformat(),'interval_seconds':3600}
    ident=approve_source(prod_store,manifest,runtime)
    return runtime,ident,manifest

@pytest.mark.parametrize('url',['http://example.org','https://localhost','https://user:pass@example.org','https://example.org:8080','https://example.org/#x','https://example.org\\@localhost'])
def test_unsafe_url(url):
    with pytest.raises(PermissionError):checked_url(url)

@pytest.mark.parametrize('ip',['127.0.0.1','10.0.0.1','169.254.169.254','::1','::ffff:127.0.0.1','192.0.2.1','224.0.0.1'])
def test_nonpublic_dns(ip):
    with pytest.raises(PermissionError):public_ips('example.org',lambda *a,**k:[(0,0,0,'',(ip,443))])

def test_public_dns():assert public_ips('example.org',lambda *a,**k:[(0,0,0,'',('1.1.1.1',443))])==['1.1.1.1']

def test_policy_default_and_expiry(prod_store,approved):
    runtime,ident,m=approved
    assert tick(prod_store,RuntimePolicy())=='disabled'
    with pytest.raises(ValueError):approve_source(prod_store,m,runtime)
    with prod_store.engine.begin() as c:
        assert schedule(c)==1;assert schedule(c)==0;j=lease(c);assert j
        c.execute(update(source_policies).where(source_policies.c.id==ident).values(expires_at=utcnow()-timedelta(seconds=1)))
    assert run_job(prod_store,j,runtime,lambda *_:pytest.fail('Network called on expired policy'))=='blocked'


def test_fence_budget_and_retry(prod_store,approved):
    runtime,ident,_=approved;t=utcnow()
    with prod_store.engine.begin() as c:
        schedule(c,t);j=lease(c,t,seconds=1);reserve_fetch(c,j,2,t)
        with pytest.raises(PermissionError):reserve_fetch(c,j,2,t)
        replacement=lease(c,t+timedelta(seconds=2));assert replacement['token']!=j['token']
        with pytest.raises(PermissionError):finish(c,j,'completed',now=t+timedelta(seconds=2))
        reserve_fetch(c,replacement,2,t+timedelta(seconds=2));finish(c,replacement,'completed',now=t+timedelta(seconds=2))
        assert c.execute(select(quotas.c.used)).scalar_one()==2


def test_fetch_rejects_redirect_and_compression(approved):
    runtime,_,_=approved
    from datetime import datetime, timezone
    p={'enabled':True,'expires_at':utcnow()+timedelta(days=1),'adapter':'rss','approved_by':'x','licence':'x','purpose':'x','allowed_fields':'["event_title"]','interval_seconds':3600,'url':'https://example.org/feed'}
    class Response:
        status=302
        def getheader(self,k,default=None):return default
        def read(self,n):pytest.fail('Redirect body read')
    class Connection:
        def __init__(self,host,ip):assert (host,ip)==('example.org','1.1.1.1')
        def request(self,*a,**kw):pass
        def getresponse(self):return Response()
        def close(self):pass
    with pytest.raises(PermissionError):fetch(p,runtime,resolver=lambda *a,**k:[(0,0,0,'',('1.1.1.1',443))],connection=Connection)
    Response.status=200
    Response.getheader=lambda self,k,default=None:'gzip' if k=='Content-Encoding' else default
    with pytest.raises(ValueError):fetch(p,runtime,resolver=lambda *a,**k:[(0,0,0,'',('1.1.1.1',443))],connection=Connection)


def test_adapters():
    assert parse(b'{"result":{"resources":[{"url":"https://example.org/data.csv"}]}}','ckan_catalogue')[0][0]=='resource_url'
    assert parse(b'{"data":[{"id":"LEI-FIXTURE"}]}','gleif')[0][1]=='LEI-FIXTURE'
    assert parse(b'<rss><channel><item><title>New warehouse</title></item></channel></rss>','rss')[0][1]=='New warehouse'
    assert parse(b'<html><title>Synthetic company</title><meta name="description" content="industrial food"></html>','company_page')[1][1]=='industrial food'


def test_ingestion_replay_budget_and_policy_race(prod_store,approved):
    runtime,ident,m=approved;raw=b'{"companies":[{"name":"Synthetic Food Ltd"},{"name":"Synthetic Packaging Ltd"}]}'
    for i in range(2):
        with prod_store.engine.begin() as c:
            c.execute(update(source_policies).values(next_due=utcnow()-timedelta(seconds=1+i)));schedule(c);j=lease(c)
        assert run_job(prod_store,j,runtime,lambda *_:(raw,{'etag':'v1'}))=='completed'
    with prod_store.engine.begin() as c:
        assert c.execute(select(func.count()).select_from(claims)).scalar_one()==2
        c.execute(update(source_policies).values(next_due=utcnow()-timedelta(seconds=1)));schedule(c);j=lease(c)
    assert run_job(prod_store,j,runtime,lambda *_:pytest.fail('Budget bypass'))=='blocked'


def test_policy_revoked_during_fetch(prod_store,approved):
    runtime,ident,_=approved
    with prod_store.engine.begin() as c:schedule(c);j=lease(c)
    def revoke(*_):
        with prod_store.engine.begin() as c:c.execute(update(source_policies).values(enabled=False))
        return b'{"companies":[{"name":"Must not commit"}]}',{}
    assert run_job(prod_store,j,runtime,revoke)=='blocked'
    with prod_store.engine.connect() as c:assert c.execute(select(func.count()).select_from(claims)).scalar_one()==0


def test_semantic_signals_and_controlled_verification(prod_store,seeded):
    with prod_store.engine.begin() as c:
        assert search(prod_store,c,'food warehouse')[0]['id']==seeded['a']
        out=search(prod_store,c,'unmatched',semantic=lambda q,docs:[.7]*len(docs));assert out and out[0]['semantic_used']
        assert signals(prod_store,c,seeded['a'])[0]['intent_confirmed'] is False
        assert identity_candidates(c,'ignored','900001')[0]['id']==seeded['a']
        v=ControlledVerifier('mock',lambda _: {'status':'valid','catch_all':True},frozenset({'synthetic.person@example.org'}))
        r=record_controlled(prod_store,c,seeded['contact'],v);assert r['mailbox']=='catch_all_unknown_mailbox' and not r['independent']
        with pytest.raises(PermissionError):v.verify('unknown@example.org')
        prod_store.suppress(c,seeded['p'],'objection')
        with pytest.raises(PermissionError):record_controlled(prod_store,c,seeded['contact'],v)


def test_api_authorization_and_suppression(app,auth,seeded):
    client=TestClient(app);h=lambda r:{'Authorization':'Bearer '+auth['token'](r)};a=seeded['a']
    assert client.get('/v1/accounts').status_code==401
    assert client.get('/v1/accounts',headers={'Authorization':'Bearer '+auth['token'](aud='wrong')}).status_code==401
    assert client.get('/v1/accounts?limit=101',headers=h('sales')).status_code==422
    assert client.get('/v1/jobs',headers=h('sales')).status_code==403
    r=client.get('/v1/accounts/'+a,headers=h('sales'));assert r.status_code==200 and 'synthetic.person@example.org' not in r.text and r.json()['qualification']['status']=='provisional'
    assert client.get('/v1/accounts/'+seeded['p'],headers=h('owner')).status_code==404
    review={'decision':'retracted','expected_status':'accepted','reason':'synthetic correction'}
    assert client.post('/v1/claims/'+seeded['contact']+'/reviews',json=review,headers=h('owner')).status_code==403
    assert client.post('/v1/claims/'+seeded['event']+'/reviews',json=review,headers=h('sales')).status_code==403
    assert client.post('/v1/claims/'+seeded['event']+'/reviews',json=review,headers=h('reviewer')).status_code==200
    assert client.get('/v1/accounts/'+a+'/signals',headers=h('sales')).json()['items']==[]
    assert client.post('/v1/suppressions',json={'entity_id':a,'reason':'test'},headers=h('owner')).status_code==200
    assert client.get('/v1/accounts/'+a,headers=h('sales')).status_code==404
    assert all(x['id']!=a for x in client.post('/v1/search',json={'query':'food'},headers=h('sales')).json()['items'])


def test_model_checksum(tmp_path):
    from lead_engine.semantic import model_digest,load_local_scorer
    (tmp_path/'model.json').write_text('{}');before=model_digest(tmp_path);(tmp_path/'model.json').write_text('{"changed":true}')
    assert model_digest(tmp_path)!=before
    with pytest.raises(ValueError):load_local_scorer(tmp_path,before)


def test_expired_role_and_relationship(prod_store,seeded,tmp_path):
    from lead_engine.graph import company_neighbors
    from lead_engine.workflow import contact_research
    with prod_store.engine.begin() as c:
        c.execute(update(claims).where(claims.c.id==seeded['rel']).values(valid_to='2000-01-01'))
        assert company_neighbors(prod_store,c,seeded['a'])==[]
        prod_store.claim(c,seeded['p'],'works_at',{},seeded['snap'],'fixture',object_id=seeded['a'],status='accepted',valid_to='2000-01-01')
        prod_store.claim(c,seeded['a'],'mail_domain','example.org',seeded['snap'],'fixture',status='accepted')
    with pytest.raises(PermissionError):contact_research(prod_store,seeded['p'],seeded['a'],'Synthetic','Person','example.org',[],approved=True)


def test_end_to_end_acquisition_review_api(prod_store,approved,app,auth):
    runtime,ident,_=approved
    with prod_store.engine.begin() as c:schedule(c);j=lease(c)
    assert run_job(prod_store,j,runtime,lambda *_:(b'{"companies":[{"name":"Synthetic Factory"}]}',{}))=='completed'
    with prod_store.engine.connect() as c:r=c.execute(select(claims)).mappings().one();claim_id=r['id'];subject=r['subject_id']
    client=TestClient(app);headers={'Authorization':'Bearer '+auth['token']('owner')}
    assert client.post('/v1/claims/'+claim_id+'/reviews',json={'decision':'accepted','expected_status':'observed','reason':'synthetic review'},headers=headers).status_code==200
    assert client.get('/v1/accounts/'+subject,headers=headers).json()['qualification']['status']=='provisional'
    assert client.post('/v1/search',json={'query':'factory'},headers=headers).json()['items'][0]['id']==subject
    assert client.post('/v1/suppressions',json={'entity_id':subject,'reason':'synthetic'},headers=headers).status_code==200
    assert client.post('/v1/search',json={'query':'factory'},headers=headers).json()['items']==[]


def test_company_metadata_grouped_and_rss_not_company(prod_store,approved):
    runtime,ident,manifest=approved
    with prod_store.engine.begin() as c:c.execute(update(source_policies).where(source_policies.c.id==ident).values(adapter='company_page',allowed_fields='["company_name","description"]'));schedule(c);j=lease(c)
    assert run_job(prod_store,j,runtime,lambda *_:(b'<title>Synthetic Factory</title><meta name="description" content="packaging">',{}))=='completed'
    with prod_store.engine.connect() as c:
        records=c.execute(select(claims.c.subject_id)).scalars().all();assert len(records)==2 and len(set(records))==1
    p={**manifest,'source_id':'rss-fixture','adapter':'rss','allowed_fields':['event_title'],'url':'https://example.org/rss'};approve_source(prod_store,p,runtime)
    with prod_store.engine.begin() as c:schedule(c);j=lease(c)
    assert run_job(prod_store,j,runtime,lambda *_:(b'<rss><item><title>New warehouse</title></item></rss>',{}))=='completed'
    with prod_store.engine.connect() as c:assert c.execute(select(func.count()).select_from(entities).where(entities.c.kind=='discovery_candidate')).scalar_one()==1
