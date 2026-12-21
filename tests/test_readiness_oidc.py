from urllib.parse import urlsplit, parse_qs
from datetime import datetime, timedelta, timezone
import json, os, threading, time
import jwt, httpx, pytest, uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from lead_engine.oidc import Config, Sessions
from lead_engine.api import create_app

def test_oidc_session_pkce_csrf(prod_store):
    conf=Config('https://idp.example.org/realms/kw','kw-ui','synthetic-secret','https://app.example.org/auth/callback')
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()));jwk.update(kid='key1',use='sig',alg='RS256')
    state={}
    def handler(request):
        if request.url.path.endswith('/certs'):return httpx.Response(200,json={'keys':[jwk]})
        assert request.url.path.endswith('/token')
        body=parse_qs(request.content.decode())
        assert body['code_verifier'][0]
        now=datetime.now(timezone.utc)
        common={'iss':conf.issuer,'aud':conf.client_id,'sub':'synthetic','iat':now,'exp':now+timedelta(minutes=5)}
        sign=lambda d:jwt.encode(d,key,algorithm='RS256',headers={'kid':'key1'})
        return httpx.Response(200,json={'id_token':sign({**common,'nonce':state['nonce']}),'access_token':sign({**common,'typ':'Bearer','azp':conf.client_id,'realm_access':{'roles':['kw-owner']}})})
    client=TestClient(create_app(prod_store,oidc_config=conf,oidc_client=httpx.Client(transport=httpx.MockTransport(handler))),base_url='https://app.example.org',follow_redirects=False)
    assert client.get('/v1/accounts').status_code==401
    begin=client.get('/auth/login');assert begin.status_code==303
    query=parse_qs(urlsplit(begin.headers['location']).query);state['nonce']=query['nonce'][0]
    assert query['code_challenge_method']==['S256']
    assert client.get('/auth/callback?state=bad&code=x').status_code==401
    callback=client.get('/auth/callback',params={'state':query['state'][0],'code':'synthetic'});assert callback.status_code==303
    assert 'HttpOnly' in callback.headers['set-cookie'] and 'Secure' in callback.headers['set-cookie']
    auth=client.get('/auth/session').json()
    assert auth['roles']==['owner']
    assert client.get('/v1/accounts').status_code==200
    assert client.post('/v1/search',json={'query':'food'}).status_code==403
    assert client.post('/v1/search',json={'query':'food'},headers={'x-csrf-token':auth['csrf']}).status_code==200
    assert client.post('/auth/logout',headers={'x-csrf-token':auth['csrf']}).status_code==200
    assert client.get('/v1/accounts').status_code==401

def test_oidc_https_required():
    with pytest.raises(ValueError):Config('http://idp.example.org','x','y','https://app.example.org/auth/callback')

@pytest.mark.e2e
def test_real_keycloak_login_and_logout(prod_store,seeded,monkeypatch):
    if os.environ.get('KW_REQUIRE_KEYCLOAK')!='1':
        pytest.skip('Real Keycloak fixture not enabled outside CI')
    from playwright.sync_api import sync_playwright,expect
    monkeypatch.setenv('KW_SALES_WORKSPACE_ONLY','1')
    conf=Config('http://127.0.0.1:8081/realms/kw-ci','kw-ui','synthetic-ci-only-client','http://127.0.0.1:8001/auth/callback',True)
    server=uvicorn.Server(uvicorn.Config(create_app(prod_store,oidc_config=conf),host='127.0.0.1',port=8001,log_level='error',access_log=False))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    try:
        until=time.monotonic()+15
        while not server.started and time.monotonic()<until:time.sleep(.05)
        assert server.started
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=['--no-sandbox'])
            page=browser.new_page();page.goto('http://127.0.0.1:8001')
            page.get_by_role('link',name='Sign in').click()
            page.locator('#username').fill('synthetic-owner')
            page.locator('#password').fill('SyntheticOnly-123!')
            page.locator('#kc-login').click()
            expect(page.get_by_role('heading',name='Sales overview')).to_be_visible(timeout=20000)
            expect(page.get_by_role('button',name='Research',exact=True)).to_have_count(0)
            expect(page.get_by_role('button',name='Research Studio')).to_be_visible()
            page.get_by_role('button',name='Corrections',exact=False).click()
            expect(page.get_by_role('heading',name='Contact corrections')).to_be_visible()
            expect(page.get_by_text('No outstanding corrections')).to_be_visible()
            assert page.request.get('http://127.0.0.1:8001/research').status==404
            assert page.request.get('http://127.0.0.1:8001/v1/sales/overview').status==200
            assert page.evaluate('localStorage.length + sessionStorage.length')==0
            assert 'kw_session' not in page.evaluate('document.cookie')
            page.get_by_role('button',name='Sign out').click()
            expect(page.get_by_text('Not connected')).to_be_visible()
            assert page.request.get('http://127.0.0.1:8001/v1/sales/overview').status==401
            browser.close()
    finally:
        server.should_exit=True;thread.join(10)
