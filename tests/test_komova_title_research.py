"""Synthetic request through the delegated chat API, bounded worker and real XLSX."""
from datetime import timedelta
import io
import json
from zipfile import ZipFile
from xml.etree import ElementTree

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,update

from lead_engine import contact_queue, demand, title_research, wake
from lead_engine.api import create_app
from lead_engine.komova_auth import Config, ORIGIN
from lead_engine.production_store import utcnow,source_policies
from lead_engine.search_manager import Batch
from lead_engine.store import claims


def configure(monkeypatch,tmp_path,providers=('parallel',)):
    monkeypatch.setenv('KW_KLI_RESEARCH_APPROVAL',json.dumps(dict(
        approved_by='test owner',permission_ref='synthetic only',providers=list(providers),
        expires_at=(utcnow()+timedelta(days=1)).isoformat(),max_queries=2)))
    monkeypatch.setenv('KW_KLI_QUOTA_PATH',str(tmp_path/'usage.sqlite'))
    monkeypatch.setenv('KW_RESEARCH_WAKE_SECRET','a'*40)
    monkeypatch.setenv('KW_MCP_ENABLED','1')
    monkeypatch.setenv('KW_KOMOVA_CHAT_MCP_ENABLED','1')


def company(store,seeded):
    cid=seeded['a']
    with store.engine.begin() as c:
        store.claim(c,cid,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},
                    seeded['snap'],'registry',status='observed')
        store.claim(c,cid,'mail_domain','example.org',seeded['snap'],'domain',status='accepted')
    return cid


def seed_request(store,cid,**kwargs):
    body=demand.LeadRequest(request_key='new-request',count=1,account_ids=[cid],only_new=False,
                            identity_v2=True,title_ids=['finance.controller'],**kwargs)
    rid=demand.submit(store,'owner',body)
    demand.step(store,'owner',rid)
    contact_queue.request_wake(store,'owner',rid)
    return rid


def profiles():
    return Batch([dict(url='https://www.linkedin.com/in/'+slug,
        title=f'{name} - {title} at Synthetic Industrial Foods | LinkedIn',excerpt='PRIVATE_SENTINEL')
        for name,slug,title in [('Ann Smith','ann-smith','Financial Controller'),
            ('Pat Stone','pat-stone','Managing Director'),('Sam Green','sam-green','Operations Director')]])


def test_komova_generates_research_workbook_without_manual_cli(prod_store,seeded,tmp_path,monkeypatch):
    configure(monkeypatch,tmp_path)
    cid=company(prod_store,seeded)
    admin,member,other=['kli1_'+x*40 for x in 'ABC']
    demoted=set()
    def auth(req):
        token=req.headers['authorization'][7:]
        return httpx.Response(200,json=dict(id={admin:'owner',member:'member',other:'other'}[token],
            role='member' if token==member or token in demoted else 'admin',audience='lead-intelligence-mcp',mustChangePassword=False))
    calls=[]
    def search(provider,name,domain,job):
        calls.append(job)
        return profiles()
    def dispatch(ident):
        contact_queue.run_request(prod_store,ident,fetcher=lambda *_:pytest.fail('Unapproved crawl'),
                                  identity_fetch=search)
    monkeypatch.setattr(wake,'dispatch',dispatch)
    app=create_app(prod_store,komova_config=Config(frozenset(),'managed_roles',frozenset({'member'})),
        komova_client=httpx.Client(transport=httpx.MockTransport(auth)),contact_reader=prod_store)
    with TestClient(app,base_url=ORIGIN) as client:
        def rpc(token,name=None,args=None):
            data=client.post('/mcp',headers={'Authorization':'Bearer '+token},json={
                'jsonrpc':'2.0','id':1,'method':'tools/call' if name else 'tools/list',
                'params':dict(name=name,arguments=args) if name else {}}).json()['result']
            if not name:
                return next(t for t in data['tools'] if t['name']=='generate_leads')['inputSchema']['properties']
            return data if data['isError'] else json.loads(data['content'][0]['text'])
        assert 'identity_v2' in rpc(admin) and 'identity_v2' not in rpc(member)
        args=dict(request_key='example-request',count=1,account_ids=[cid],only_new=False,
                  identity_v2=True,title_ids=['finance.controller'],match_mode='related')
        assert rpc(member,'generate_leads',args)['isError']
        first=rpc(admin,'generate_leads',args)
        rid=first['id']
        status=rpc(admin,'lead_status',dict(request_id=rid))
        assert status['research']['title_research']['state']=='completed', status['research']
        assert not status['live_discovery']
        assert status['research']['title_research']['matches']==1
        assert status['research']['title_research']['operations_fallback']==1
        assert len(calls)==2 and 'Financial Controller' in calls[0]['search_queries'][0]
        assert 'Ann Smith' not in json.dumps(status)
        assert not rpc(admin,'reviewed_contacts',dict(request_id=rid,offset=0,limit=1))['items'][0]['contact_display_name']
        assert rpc(admin,'generate_leads',args)['id']==rid and len(calls)==2
        path='/mcp/lead-requests/'+rid+'/spreadsheet'
        assert client.get(path,headers={'Authorization':'Bearer '+other}).status_code==404
        response=client.get(path,headers={'Authorization':'Bearer '+admin})
        with ZipFile(io.BytesIO(response.content)) as z:
            for file in z.namelist():
                ElementTree.fromstring(z.read(file))
            assert b'Pending matches' in z.read('xl/workbook.xml')
            assert b'Ann Smith' not in z.read('xl/worksheets/sheet1.xml')
            for n,name in [(3,b'Ann Smith'),(4,b'Pat Stone'),(5,b'Sam Green')]:
                sheet=z.read(f'xl/worksheets/sheet{n}.xml')
                assert name in sheet and b'probable' in sheet and b'PRIVATE_SENTINEL' not in sheet
        with prod_store.engine.connect() as c:
            assert 'PRIVATE_SENTINEL' not in c.execute(select(title_research.runs.c.payload)).scalar_one()
        demoted.add(admin)
        assert rpc(admin,'start_research',dict(request_id=rid))['isError']
        assert b'Pending matches' not in ZipFile(io.BytesIO(client.get(path,
            headers={'Authorization':'Bearer '+admin}).content)).read('xl/workbook.xml')
        demoted.clear()
        contact_queue.cancel(prod_store,rid)
        assert b'Pending matches' not in ZipFile(io.BytesIO(client.get(path,
            headers={'Authorization':'Bearer '+admin}).content)).read('xl/workbook.xml')


def test_approved_pages_rechecked_at_download(prod_store,seeded,tmp_path,monkeypatch):
    configure(monkeypatch,tmp_path,[])
    cid=company(prod_store,seeded)
    rid=seed_request(prod_store,cid)
    policy=contact_queue.register(prod_store,dict(company_id=cid,source_id='sample',url='https://example.org/team',
        approved_by='test',licence='synthetic',purpose='professional business contact research',
        expires_at=(utcnow()+timedelta(days=1)).isoformat(),allowed_fields=['role','profile','email','phone'],
        domain='example.org',permission_ref='fixture',version=1))
    html=b'<h3>Ann Smith</h3><p>Financial Controller</p>'
    result=contact_queue.run_request(prod_store,rid,fetcher=lambda *_:(html,{}))
    assert result['title_research']['state']=='completed'
    assert title_research.projected(prod_store,rid,[cid])[0]['name']=='Ann Smith'
    with prod_store.engine.begin() as c:
        c.execute(update(source_policies).where(source_policies.c.id==policy).values(enabled=False))
    assert not title_research.projected(prod_store,rid,[cid])


def test_identity_research_fails_closed_and_respects_target_fields(prod_store,seeded,tmp_path,monkeypatch):
    configure(monkeypatch,tmp_path)
    cid=company(prod_store,seeded)
    rid=seed_request(prod_store,cid,target_fields=['role'])
    result=contact_queue.run_request(prod_store,rid,fetcher=lambda *_:None,identity_fetch=lambda *_:profiles())
    assert result['title_research']['searches']==2
    rows=title_research.projected(prod_store,rid,[cid])
    assert len(rows)==3
    assert all(not any(r[k] for k in ('phone','profile','predicted','published','sources')) for r in rows)
    with prod_store.engine.begin() as c:
        c.execute(update(claims).where(claims.c.predicate=='mail_domain').values(status='retracted'))
    assert not title_research.projected(prod_store,rid,[cid])
    monkeypatch.delenv('KW_KLI_RESEARCH_APPROVAL')
    assert not title_research.approval()


def test_v2_preserves_title_priority_and_rejects_malformed_input():
    args=dict(request_key='request-key',identity_v2=True,title_ids=['ops.manager','finance.controller'])
    assert demand.LeadRequest(**args).title_ids==args['title_ids']
    for value in [dict(identity_v2='yes'),dict(custom_titles=['test@example.org']),dict(providers=['parallel'])]:
        with pytest.raises(ValueError):
            demand.LeadRequest(**{**args,**value})


def test_cancel_during_search_stops_dispatch_and_discards_contacts(prod_store,seeded,tmp_path,monkeypatch):
    configure(monkeypatch,tmp_path)
    cid=company(prod_store,seeded)
    rid=seed_request(prod_store,cid)
    calls=[]
    def interrupt(*args):
        calls.append(args)
        contact_queue.cancel(prod_store,rid)
        return profiles()
    state=contact_queue.run_request(prod_store,rid,fetcher=lambda *_:None,identity_fetch=interrupt)
    assert state['state']=='cancelled'
    assert len(calls)==1
    assert not title_research.projected(prod_store,rid,[cid])
    with prod_store.engine.connect() as c:
        assert c.execute(select(title_research.runs.c.payload)).scalar_one()=='{}'


def test_no_reviewed_domain_never_queries_search(prod_store,seeded,tmp_path,monkeypatch):
    configure(monkeypatch,tmp_path)
    cid=company(prod_store,seeded)
    rid=seed_request(prod_store,cid)
    with prod_store.engine.begin() as c:
        c.execute(update(claims).where(claims.c.predicate=='mail_domain').values(status='retracted'))
    state=contact_queue.run_request(prod_store,rid,fetcher=lambda *_:None,
        identity_fetch=lambda *_:pytest.fail('Unapproved lookup'))
    assert state['title_research']['state']=='blocked'
    assert state['title_research']['searches']==0


@pytest.mark.parametrize('condition', ['missing', 'expired', 'mismatched'])
def test_private_research_rejects_unavailable_or_mismatched_authority(
        condition, prod_store, seeded, tmp_path, monkeypatch):
    from lead_engine import contact_worker_api

    configure(monkeypatch, tmp_path)
    cid = company(prod_store, seeded)
    rid = seed_request(prod_store, cid)
    config = title_research.approval()
    if condition == 'missing':
        monkeypatch.delenv('KW_KLI_RESEARCH_APPROVAL')
    else:
        changes = (dict(expires_at=utcnow() - timedelta(seconds=1)) if condition == 'expired'
                   else dict(permission_ref='different synthetic permission'))
        monkeypatch.setenv('KW_KLI_RESEARCH_APPROVAL', config.model_copy(update=changes).model_dump_json())
    assert bool(title_research.approval()) == (condition == 'mismatched')

    monkeypatch.setattr('lead_engine.api.jwt.decode', lambda *args, **kwargs: dict(sub='owner', roles=['owner']))
    monkeypatch.setattr(wake, 'dispatch', lambda *_: pytest.fail('API dispatched an invalid wake'))
    api = create_app(prod_store, issuer='synthetic', audience='synthetic', public_key='synthetic',
                     contact_reader=prod_store)
    with TestClient(api) as client:
        response = client.post(f'/v1/lead-requests/{rid}/research',
                               headers={'Authorization': 'Bearer synthetic'})
    assert response.status_code == (409 if condition == 'mismatched' else 503)

    def acquisition(*args, **kwargs):
        pytest.fail('Worker attempted acquisition with invalid authority')

    monkeypatch.setattr(contact_worker_api, 'enqueue', acquisition)
    monkeypatch.setattr(contact_worker_api, 'run_request', acquisition)
    secret = 'a' * 40
    stamp = str(int(utcnow().timestamp()))
    signature = wake.signature(secret, 'run', rid, stamp)
    with TestClient(contact_worker_api.create_app(prod_store, secret, acquisition)) as client:
        response = client.post('/internal/run', json={'request_id': rid},
                               headers={'X-KW-Wake-Timestamp': stamp, 'X-KW-Wake-Signature': signature})
    assert response.status_code == 409
    with pytest.raises(PermissionError):
        contact_queue.run_request(prod_store, rid, fetcher=acquisition, identity_fetch=acquisition)

    with prod_store.engine.connect() as c:
        assert c.execute(select(title_research.runs)).first() is None
