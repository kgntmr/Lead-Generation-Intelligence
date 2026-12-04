"""Shared Komova authorization, request isolation and MCP revocation."""
import httpx
import pytest
from fastapi.testclient import TestClient
from lead_engine.api import create_app
from lead_engine.komova_auth import Config,ORIGIN,UPSTREAM
from lead_engine.demand import LeadRequest,submit


def test_managed_roles_fail_closed(monkeypatch):
    cfg=Config(frozenset(), 'managed_roles', frozenset({'member','restricted'}))
    assert cfg.access('a','admin')=='owner'
    assert cfg.access('b','member')=='lead_user'
    assert cfg.access('c','restricted')=='lead_user'
    assert cfg.access('d','unknown') is None
    assert cfg.access('d',None) is None
    assert cfg.access('','admin') is None
    assert Config(frozenset({'a'})).access('a','member') is None
    assert Config(frozenset({'a'}),'managed_roles',frozenset({'member'})).access('b','member') is None
    with pytest.raises(ValueError):Config(frozenset())
    with pytest.raises(ValueError):Config(frozenset(),'managed_roles',frozenset({'admin'}))


def test_shared_requests_and_mcp_isolated(prod_store,seeded,monkeypatch):
    # A worker wake requires an eligible company selection. The shared auth
    # fixture supplies a description but no structured sector observation.
    with prod_store.engine.begin() as c:
        prod_store.claim(c,seeded['a'],'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},seeded['snap'],'synthetic registry',status='observed')
    monkeypatch.setenv('KW_MCP_ENABLED','1')
    monkeypatch.delenv('KW_RESEARCH_WAKE_SECRET',raising=False)
    profiles={'admin':{'id':'a','role':'admin'},'member':{'id':'b','role':'member'},
              'restricted':{'id':'c','role':'restricted'},'unknown':{'id':'d','role':'unknown'}}
    tokens={k:'synthetic-komova-token-'+k for k in profiles}
    def upstream(req):
        if str(req.url)==UPSTREAM+'/auth/login':
            import json
            k=json.loads(req.content)['email'].split('@')[0]
            return httpx.Response(200,json={'token':tokens[k],'mustChangePassword':False})
        if str(req.url)==UPSTREAM+'/auth/me':
            k=next((k for k,t in tokens.items() if req.headers.get('authorization')=='Bearer '+t),None)
            if k not in profiles:return httpx.Response(401)
            return httpx.Response(200,json={'mustChangePassword':False,**profiles[k]})
        return httpx.Response(200,json={})
    from lead_engine import wake
    dispatched=[]
    monkeypatch.setattr(wake,'dispatch',lambda ident,action='run':dispatched.append((ident,action)))
    app=create_app(prod_store,komova_config=Config(frozenset(),'managed_roles',frozenset({'member','restricted'})),
        komova_client=httpx.Client(transport=httpx.MockTransport(upstream)),contact_reader=prod_store)
    def login(client,k):
        r=client.post('/auth/komova/login',headers={'Origin':ORIGIN},json={'email':k+'@example.org','password':'synthetic'})
        assert r.status_code==200
        s=client.get('/auth/session').json()
        return s,{'Origin':ORIGIN,'X-CSRF-Token':s['csrf']}
    with TestClient(app,base_url=ORIGIN) as admin, TestClient(app,base_url=ORIGIN) as member, TestClient(app,base_url=ORIGIN) as restricted, TestClient(app,base_url=ORIGIN) as denied:
        sa,ha=login(admin,'admin');sm,hm=login(member,'member');sr,hr=login(restricted,'restricted')
        assert sa['roles']==['owner'] and sm['roles']==sr['roles']==['lead_user']
        assert denied.post('/auth/komova/login',headers={'Origin':ORIGIN},json={'email':'unknown@example.org','password':'synthetic'}).status_code==401
        assert member.post('/v1/lead-requests',json={'request_key':'shared-key-01'}).status_code==403
        body={'request_key':'shared-key-01','count':1}
        ar=admin.post('/v1/lead-requests',headers=ha,json=body).json()['id']
        mr=member.post('/v1/lead-requests',headers=hm,json=body).json()['id']
        assert ar!=mr
        for path in ('','/research','/contacts'):
            assert member.get('/v1/lead-requests/'+ar+path).status_code==404
        for path in ('/advance','/export','/research','/research-cancel','/cancel','/resume'):
            assert member.post('/v1/lead-requests/'+ar+path,headers=hm,json={}).status_code==404
        advanced=member.post('/v1/lead-requests/'+mr+'/advance',headers=hm,json={})
        assert advanced.status_code==200 and advanced.json()['selected_companies']==1
        assert dispatched==[]
        assert member.get('/v1/lead-requests/'+mr+'/contacts').status_code==200
        csv=member.post('/v1/lead-requests/'+mr+'/export',headers=hm,json={})
        assert csv.status_code==200 and csv.headers['content-type'].startswith('text/csv')
        monkeypatch.setenv('KW_RESEARCH_WAKE_SECRET','a'*40)
        assert member.post('/v1/lead-requests/'+mr+'/research',headers=hm,json={}).status_code==202
        assert dispatched==[(mr,'run')]
        assert restricted.post('/v1/lead-requests/'+mr+'/research-cancel',headers=hr,json={}).status_code==404
        assert member.post('/v1/lead-requests/'+mr+'/research-cancel',headers=hm,json={}).status_code==200
        assert dispatched==[(mr,'run'),(mr,'cancel')]
        assert member.get('/v1/sources').status_code==403
        assert member.get('/v1/jobs').status_code==403
        assert member.get('/v1/watchlists').status_code==403
        assert member.get('/v1/lead-requests/'+mr+'/email-intelligence').status_code==403
        assert member.post('/v1/suppressions',headers=hm,json={'entity_id':seeded['a'],'reason':'synthetic'}).status_code==403
        assert admin.get('/v1/sources').status_code==200
        minted=member.post('/auth/mcp-token',headers=hm,json={}).json()
        assert minted['scope']=='lead_user_mcp'
        def rpc(method,params=None):
            # Use a client with no cookies: remote bearer access only.
            return denied.post('/mcp',headers={'Authorization':'Bearer '+minted['token']},
                json={'jsonrpc':'2.0','id':1,'method':method,'params':params or {}})
        assert len(rpc('tools/list').json()['result']['tools'])==8
        assert rpc('tools/call',{'name':'lead_status','arguments':{'request_id':ar}}).json()['result']['isError']
        assert not rpc('tools/call',{'name':'reviewed_contacts','arguments':{'request_id':mr}}).json()['result']['isError']
        # Role revocation and account deletion take effect on the next call.
        profiles['member']['role']='unknown'
        assert rpc('tools/list').status_code==401
        assert member.get('/auth/session').status_code==401
        profiles['admin']['role']='member'
        assert admin.get('/auth/session').json()['roles']==['lead_user']
        assert admin.get('/v1/sources').status_code==403


def test_global_request_admission(prod_store):
    for i in range(12):
        submit(prod_store,'synthetic-'+str(i),LeadRequest(request_key='shared-admission-'+str(i)))
    with pytest.raises(ValueError,match='Shared request capacity'):
        submit(prod_store,'another-actor',LeadRequest(request_key='shared-admission-13'))
