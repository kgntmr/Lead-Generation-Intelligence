"""Dedicated Komova Chat MCP credential: upstream introspection and actor isolation."""
import httpx
from fastapi.testclient import TestClient
from lead_engine.api import create_app
from lead_engine.komova_auth import Config, ORIGIN, UPSTREAM

def test_delegated_chat_mcp_scope_and_isolation(prod_store, seeded, monkeypatch):
    monkeypatch.setenv('KW_MCP_ENABLED','1')
    monkeypatch.setenv('KW_KOMOVA_CHAT_MCP_ENABLED','1')
    profiles={
        'kli1_'+'A'*40:{'id':'admin-a','role':'admin','audience':'lead-intelligence-mcp','mustChangePassword':False},
        'kli1_'+'B'*40:{'id':'member-b','role':'member','audience':'lead-intelligence-mcp','mustChangePassword':False},
        'kli1_'+'C'*40:{'id':'restricted-c','role':'restricted','audience':'lead-intelligence-mcp','mustChangePassword':False},
    }
    calls=[]
    def upstream(req):
        calls.append(str(req.url))
        if str(req.url)!=UPSTREAM+'/auth/lead-mcp/me':return httpx.Response(401)
        p=profiles.get(req.headers.get('authorization','')[7:])
        return httpx.Response(200,json=p) if p else httpx.Response(401)
    app=create_app(prod_store,komova_config=Config(frozenset(),'managed_roles',frozenset({'member','restricted'})),
        komova_client=httpx.Client(transport=httpx.MockTransport(upstream)),contact_reader=prod_store)
    admin,member,restricted=profiles
    with TestClient(app,base_url=ORIGIN) as client:
        def rpc(token,method='tools/list',params=None):
            return client.post('/mcp',headers={'Authorization':'Bearer '+token},
                json={'jsonrpc':'2.0','id':1,'method':method,'params':params or {}})
        for credential in (admin,member,restricted):
            response=rpc(credential)
            assert response.status_code==200
            names={t['name'] for t in response.json()['result']['tools']}
            assert ('studio_config' in names)==(credential==admin)
            assert ('studio_runs' in names)==(credential==admin)
            assert 'studio_run' not in names
        monkeypatch.setenv('KW_STUDIO_MCP_EXECUTE','1')
        assert 'studio_run' in {t['name'] for t in rpc(admin).json()['result']['tools']}
        assert 'studio_run' not in {t['name'] for t in rpc(restricted).json()['result']['tools']}
        monkeypatch.delenv('KW_STUDIO_MCP_EXECUTE')

        assert rpc('kli1_'+'D'*40).status_code==401
        assert client.get('/v1/accounts',headers={'Authorization':'Bearer '+admin}).status_code==401
        assert client.get('/auth/session',headers={'Authorization':'Bearer '+member}).status_code==401
        def invoke(token,tool,args):
            r=rpc(token,'tools/call',{'name':tool,'arguments':args})
            assert r.status_code==200
            return r.json()
        body={'request_key':'delegated-key-01','count':1}
        import json
        a=invoke(admin,'generate_leads',body)['result']
        b=invoke(member,'generate_leads',body)['result']
        assert not a['isError'] and not b['isError']
        from lead_engine import demand
        from sqlalchemy import select
        with prod_store.engine.connect() as c:
            ids=dict(c.execute(select(demand.requests.c.actor,demand.requests.c.id)).all())
        ar=ids['komova:admin-a'];br=ids['komova:member-b']
        assert ar!=br
        workbook_path='/mcp/lead-requests/'+br+'/spreadsheet'
        assert client.get(workbook_path,headers={'Authorization':'Bearer '+admin}).status_code==404
        assert client.get(workbook_path).status_code==401
        workbook=client.get(workbook_path,headers={'Authorization':'Bearer '+member})
        assert workbook.status_code==200
        assert workbook.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        assert workbook.content.startswith(b'PK')
        assert client.get('/v1/lead-requests/'+br+'/spreadsheet',headers={'Authorization':'Bearer '+member}).status_code==401
        def listed(credential,arguments=None):
            r=invoke(credential,'list_lead_requests',arguments or {})['result']
            assert not r['isError']
            return json.loads(r['content'][0]['text'])
        assert [x['request_id'] for x in listed(admin)['items']]==[ar]
        assert [x['request_id'] for x in listed(member)['items']]==[br]
        assert listed(restricted)['items']==[]
        assert listed(member)['items'][0]['request_key']=='delegated-key-01'
        assert invoke(member,'list_lead_requests',{'limit':True})['error']['code']==-32602
        assert invoke(member,'list_lead_requests',{'limit':11})['error']['code']==-32602
        assert invoke(member,'list_lead_requests',{'actor':'komova:admin-a'})['error']['code']==-32602
        with prod_store.engine.connect() as c:
            assert dict(c.execute(select(demand.requests.c.actor,demand.requests.c.id)).all())==ids
        assert invoke(member,'lead_status',{'request_id':ar})['result']['isError']
        assert invoke(restricted,'reviewed_contacts',{'request_id':br,'limit':1})['result']['isError']
        page=invoke(member,'reviewed_contacts',{'request_id':br,'offset':0,'limit':1})['result']
        assert not page['isError']
        data=json.loads(page['content'][0]['text'])
        assert len(data['items'])<=1 and data['offset']==0 and 'next_offset' in data
        assert invoke(member,'reviewed_contacts',{'request_id':br,'limit':True})['error']['code']==-32602
        profiles[member]['audience']='wrong'
        assert rpc(member).status_code==401
        profiles[member]['audience']='lead-intelligence-mcp'
        profiles[member]['mustChangePassword']=True
        assert rpc(member).status_code==401
        profiles[member]['mustChangePassword']=False
        profiles[member]['role']='unknown'
        assert rpc(member).status_code==401
        del profiles[admin]
        assert rpc(admin).status_code==401
        monkeypatch.setenv('KW_KOMOVA_CHAT_MCP_ENABLED','0')
        assert rpc(restricted).status_code==401
        assert calls and set(calls)=={UPSTREAM+'/auth/lead-mcp/me'}

def test_recent_request_recovery_order_and_bounds(prod_store):
    from lead_engine import demand
    from sqlalchemy import update
    actor='synthetic-recovery'
    ids=[]
    for i in range(3):
        rid=demand.submit(prod_store,actor,demand.LeadRequest(request_key='recovery-key-'+str(i)))
        ids.append(rid)
        with prod_store.engine.begin() as c:
            c.execute(update(demand.requests).where(demand.requests.c.id==rid).values(created_at='2026-12-01T00:00:0'+str(i)+'Z'))
    demand.submit(prod_store,'other-recovery',demand.LeadRequest(request_key='recovery-key-other'))
    result=demand.recent_requests(prod_store,actor,2)
    assert [r['request_id'] for r in result['items']]==ids[::-1][:2]
    assert result['has_more'] is True
    assert demand.recent_requests(prod_store,actor,10)['has_more'] is False
    assert demand.recent_requests(prod_store,'no-such-actor')['items']==[]
