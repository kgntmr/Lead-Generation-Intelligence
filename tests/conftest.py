import os, threading, time, socket
from datetime import datetime, timedelta, timezone
import pytest, jwt, uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from lead_engine.store import Store
from lead_engine.production_store import utcnow
from lead_engine.api import create_app

@pytest.fixture
def prod_store(tmp_path):
    return Store('sqlite:///'+str(tmp_path/'pilot.db'))

@pytest.fixture
def auth():
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    def token(role='owner',**overrides):
        now=datetime.now(timezone.utc);data={'sub':'synthetic-operator','iss':'https://issuer.example.org','aud':'kw-test','iat':now,'exp':now+timedelta(minutes=5),'roles':[role],**overrides}
        return jwt.encode(data,key,algorithm='RS256')
    return {'token':token,'issuer':'https://issuer.example.org','audience':'kw-test','public_key':key.public_key()}

@pytest.fixture
def seeded(prod_store):
    with prod_store.engine.begin() as c:
        prod_store.source(c,'fixture','Synthetic','https://example.org',True)
        snap=prod_store.snapshot(c,'fixture','f'*64)
        a=prod_store.entity(c,'legal_entity','CRO:900001','Synthetic Industrial Foods Ltd')
        b=prod_store.entity(c,'legal_entity','CRO:900002','Synthetic Packaging Ltd')
        p=prod_store.entity(c,'person','synthetic:person','Synthetic Person')
        desc=prod_store.claim(c,a,'description','Irish food manufacturer with warehouse distribution',snap,'fixture 1',status='accepted')
        event=prod_store.claim(c,a,'business_event','New warehouse expansion',snap,'fixture 2',status='accepted')
        rel=prod_store.claim(c,a,'supplies',{},snap,'fixture 3',object_id=b,status='accepted')
        contact=prod_store.claim(c,p,'professional_email_candidate',{'email':'synthetic.person@example.org'},snap,'fixture 4',object_id=a,status='accepted')
        return dict(a=a,b=b,p=p,desc=desc,event=event,rel=rel,contact=contact,snap=snap)

@pytest.fixture
def app(prod_store,auth):
    return create_app(prod_store,issuer=auth['issuer'],audience=auth['audience'],public_key=auth['public_key'])

@pytest.fixture
def browser_server(app):
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False));thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
    deadline=time.monotonic()+10
    while not server.started and time.monotonic()<deadline:time.sleep(.02)
    if not server.started:raise RuntimeError('Test server did not start')
    yield f'http://127.0.0.1:{port}'
    server.should_exit=True;thread.join(10);sock.close()
