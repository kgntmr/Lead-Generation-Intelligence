"""Independent employee onboarding, revocation and credential boundaries."""
import json
from datetime import datetime, timedelta, timezone
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from lead_engine.api import create_app
from lead_engine.komova_auth import Config, ORIGIN, UPSTREAM
from lead_engine import sales_store as s
from lead_engine import sales_employee_auth as employee

PASSWORD='Synthetic long password 97!'
NEW_PASSWORD='Another synthetic passphrase 65!'


def fixture_app(store,monkeypatch):
    monkeypatch.setenv('KW_SALES_WORKSPACE_ONLY','1')
    calls=[]
    def upstream(req):
        calls.append(str(req.url))
        if str(req.url)==UPSTREAM+'/auth/login':
            if json.loads(req.content)['email']!='owner@example.org':return httpx.Response(401)
            return httpx.Response(200,json={'token':'synthetic-upstream-owner-token','mustChangePassword':False})
        if str(req.url)==UPSTREAM+'/auth/me':return httpx.Response(200,json={'id':'owner','role':'admin','mustChangePassword':False})
        return httpx.Response(200,json={})
    app=create_app(store,komova_config=Config(frozenset({'owner'})),komova_client=httpx.Client(transport=httpx.MockTransport(upstream)))
    return app,calls


def owner_login(client):
    assert client.post('/auth/komova/login',headers={'Origin':ORIGIN},json={'email':'owner@example.org','password':'synthetic-owner'}).status_code==200
    return {'Origin':ORIGIN,'X-CSRF-Token':client.get('/auth/session').json()['csrf']}


def test_employee_invite_login_reset_and_revoke(prod_store,monkeypatch):
    app,calls=fixture_app(prod_store,monkeypatch)
    origin={'Origin':ORIGIN}
    with TestClient(app,base_url=ORIGIN) as owner,TestClient(app,base_url=ORIGIN) as rep,TestClient(app,base_url=ORIGIN) as denied:
        h=owner_login(owner)
        assert owner.get('/auth/mode').json()['employee_accounts'] is True
        assert denied.post('/v1/sales/team/employees',headers=origin,json={'name':'Fake','email':'fake@example.org'}).status_code==401
        assert owner.post('/v1/sales/team/employees',json={'name':'Synthetic Employee','email':'Rep@Example.Org'}).status_code==403
        result=owner.post('/v1/sales/team/employees',headers=h,json={'name':'Synthetic Employee','email':'Rep@Example.Org'})
        assert result.status_code==200,result.text
        created=result.json();sub=created['subject'];raw=created['invite'];assert sub.startswith('employee:') and created['email']=='rep@example.org'
        assert owner.post('/v1/sales/team/employees',headers=h,json={'name':'Duplicate','email':'rep@example.org'}).status_code==409
        team=owner.get('/v1/sales/team').json()['items'][0];assert team['email']=='rep@example.org' and not team['password_set'] and raw not in json.dumps(team)
        with prod_store.engine.connect() as c:
            row=c.execute(select(s.credentials)).mappings().one();assert row['invite_digest']==employee.digest(raw) and row['password_hash'] is None
        assert rep.post('/auth/employee/setup',json={'invite':raw,'password':PASSWORD}).status_code==403
        assert rep.post('/auth/employee/setup',headers=origin,json={'invite':raw,'password':'short'}).status_code==422
        assert rep.post('/auth/employee/login',headers=origin,json={'email':'rep@example.org','password':PASSWORD}).status_code==401
        assert rep.post('/auth/employee/setup',headers=origin,json={'invite':raw,'password':PASSWORD}).status_code==200
        assert denied.post('/auth/employee/setup',headers=origin,json={'invite':raw,'password':NEW_PASSWORD}).status_code==400
        with prod_store.engine.connect() as c:
            row=c.execute(select(s.credentials)).mappings().one();assert row['invite_digest'] is None and PASSWORD not in row['password_hash'] and row['password_hash'].startswith('pbkdf2_sha256$')
        before=len(calls)
        login=rep.post('/auth/employee/login',headers=origin,json={'email':'rep@example.org','password':PASSWORD})
        assert login.status_code==200 and len(calls)==before
        cookie=next(v for v in login.headers.get_list('set-cookie') if v.startswith(employee.COOKIE+'='));assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=strict' in cookie
        sh=rep.get('/auth/session').json();assert sh['roles']==['sales_rep'];rh={'Origin':ORIGIN,'X-CSRF-Token':sh['csrf']}
        assert rep.get('/v1/sales/session').json()['subject']==sub
        assert rep.get('/v1/sales/overview').status_code==200
        for path in ('/v1/sales/team','/v1/sales/people','/v1/sales/export'):assert rep.get(path).status_code==403
        for path in ('/research','/mcp','/v1/accounts','/auth/mcp-token'):assert rep.get(path).status_code==404
        assert rep.post('/v1/sales/team/employees',headers=rh,json={'name':'Fake','email':'fake@example.org'}).status_code==403
        assert rep.post('/auth/logout',json={}).status_code==403
        current=owner.get('/v1/sales/team').json()['items'][0]
        reset=owner.post('/v1/sales/team/employees/'+sub+'/reset',headers=h,json={'expected_version':current['version']})
        assert reset.status_code==200 and rep.get('/v1/sales/overview').status_code==401
        assert rep.post('/auth/employee/login',headers=origin,json={'email':'rep@example.org','password':PASSWORD}).status_code==401
        assert denied.post('/auth/employee/setup',headers=origin,json={'invite':reset.json()['invite'],'password':NEW_PASSWORD}).status_code==200
        assert rep.post('/auth/employee/login',headers=origin,json={'email':'rep@example.org','password':NEW_PASSWORD}).status_code==200
        current=owner.get('/v1/sales/team').json()['items'][0]
        assert owner.post('/v1/sales/team',headers=h,json={'subject':sub,'label':current['label'],'expected_version':current['version'],'active':False}).status_code==200
        current=owner.get('/v1/sales/team').json()['items'][0]
        assert owner.post('/v1/sales/team',headers=h,json={'subject':sub,'label':current['label'],'expected_version':current['version'],'active':True}).status_code==200
        assert rep.get('/v1/sales/overview').status_code==401 # re-enable never revives old session
        # No local credentials or secrets are returned in team list.
        assert 'password_hash' not in owner.get('/v1/sales/team').text and 'invite_digest' not in owner.get('/v1/sales/team').text


def test_expired_invite_and_reserved_identity(prod_store,monkeypatch):
    app,_=fixture_app(prod_store,monkeypatch)
    with TestClient(app,base_url=ORIGIN) as owner,TestClient(app,base_url=ORIGIN) as rep:
        h=owner_login(owner)
        assert owner.post('/v1/sales/team',headers=h,json={'subject':'employee:forged','label':'Fake','active':True,'expected_version':0}).status_code==422
        result=owner.post('/v1/sales/team/employees',headers=h,json={'name':'Synthetic Rep','email':'rep@example.org'}).json()
        with prod_store.engine.begin() as c:c.execute(update(s.credentials).values(invite_expires=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()))
        assert rep.post('/auth/employee/setup',headers={'Origin':ORIGIN},json={'invite':result['invite'],'password':PASSWORD}).status_code==400
        assert rep.post('/auth/employee/login',headers={'Origin':'https://evil.example.org'},json={'email':'rep@example.org','password':PASSWORD}).status_code==403
        assert rep.post('/auth/employee/login',headers={'Origin':ORIGIN},content='x'*5000).status_code==403
        for _ in range(5):assert rep.post('/auth/employee/login',headers={'Origin':ORIGIN},json={'email':'unknown@example.org','password':PASSWORD}).status_code==401
        assert rep.post('/auth/employee/login',headers={'Origin':ORIGIN},json={'email':'unknown@example.org','password':PASSWORD}).status_code==429


@pytest.mark.e2e
def test_employee_onboarding_browser(prod_store,monkeypatch,tmp_path):
    import os,socket,threading,time,uvicorn
    from playwright.sync_api import sync_playwright,expect
    import lead_engine.komova_auth as upstream
    # Use a real local HTTPS server with a disposable self-signed certificate.
    # The test browser trusts this fixture only; production origin remains fixed.
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    import ipaddress
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'127.0.0.1')])
    t=datetime.now(timezone.utc)
    cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(t-timedelta(minutes=1)).not_valid_after(t+timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False).sign(key,hashes.SHA256())
    cert_path=tmp_path/'browser-cert.pem';key_path=tmp_path/'browser-key.pem'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM));key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    sock=socket.socket();sock.bind(('127.0.0.1',0));origin='https://127.0.0.1:'+str(sock.getsockname()[1])
    monkeypatch.setattr(upstream,'ORIGIN',origin);monkeypatch.setattr(employee,'ORIGIN',origin)
    app,_=fixture_app(prod_store,monkeypatch)
    server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False,ssl_certfile=str(cert_path),ssl_keyfile=str(key_path)));thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
    try:
        deadline=time.monotonic()+10
        while not server.started and time.monotonic()<deadline:time.sleep(.02)
        assert server.started
        with sync_playwright() as pw:
            opts={'headless':True,'args':['--no-sandbox']}
            if os.environ.get('CHROMIUM_PATH'):opts['executable_path']=os.environ['CHROMIUM_PATH']
            browser=pw.chromium.launch(**opts)
            owner=browser.new_page(viewport={'width':1440,'height':1000},ignore_https_errors=True);owner.goto(origin)
            expect(owner.locator('#login-status')).to_have_text('Not connected')
            owner.locator('#login-email').fill('owner@example.org')
            owner.locator('#login-password').fill('synthetic-owner');owner.get_by_role('button',name='Sign in',exact=True).click()
            expect(owner.get_by_role('heading',name='Sales overview')).to_be_visible()
            owner.locator('button[data-route=team]').click();owner.get_by_label('Employee name').fill('Synthetic New Employee');owner.locator('#screen').get_by_label('Work email',exact=True).fill('new@example.org')
            owner.get_by_role('button',name='Create employee',exact=True).click()
            expect(owner.get_by_role('heading',name='Employee setup link')).to_be_visible();link=owner.get_by_label('One-time setup link').input_value();assert '#employee-setup=' in link
            if os.environ.get('CI'):
                from pathlib import Path
                Path('browser-visuals').mkdir(exist_ok=True)
                owner.get_by_label('One-time setup link').evaluate("el=>el.value='Synthetic one-time link (redacted)'")
                owner.screenshot(path='browser-visuals/employee-create.png',full_page=True)
            rep=browser.new_page(viewport={'width':390,'height':844},ignore_https_errors=True);rep.goto(link)
            expect(rep.get_by_role('heading',name='Set your employee password')).to_be_visible();assert '#employee-setup=' not in rep.url
            rep.get_by_label('New password',exact=True).fill(PASSWORD);rep.get_by_label('Confirm password',exact=True).fill(PASSWORD);rep.get_by_role('button',name='Set password').click()
            expect(rep.get_by_text('Password set. You can now sign in.')).to_be_visible()
            expect(rep.locator('#employee-email')).to_have_value('new@example.org');rep.locator('#employee-password').fill(PASSWORD);rep.get_by_role('button',name='Sign in',exact=True).click()
            expect(rep.get_by_role('heading',name='Today',exact=True)).to_be_visible();expect(rep.locator('button[data-route=team]')).to_have_count(0)
            assert rep.evaluate('localStorage.length + sessionStorage.length')==0
            assert rep.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            if os.environ.get('CI'):rep.screenshot(path='browser-visuals/employee-first-login.png',full_page=True)
            browser.close()
    finally:server.should_exit=True;thread.join(10);sock.close()
