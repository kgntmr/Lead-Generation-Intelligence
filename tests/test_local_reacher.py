import json
from types import SimpleNamespace
import httpx
import pytest
from sqlalchemy import text
from alembic import command
from alembic.config import Config
from lead_engine.local_reacher import assess,ENDPOINT
from lead_engine.store import Store

SECRET='A'*32
ADDRESS='alex.example@example.org'


class MX:
    def resolve(self,domain,kind):
        assert (domain,kind)==('example.org','MX')
        return [SimpleNamespace(exchange='mail.example.org.')]


@pytest.fixture
def database(tmp_path,monkeypatch):
    url='sqlite:///'+str(tmp_path/'pilot.db')
    monkeypatch.setenv('KW_DATABASE_URL',url)
    command.upgrade(Config('alembic.ini'),'head')
    s=Store(url,create_schema=False)
    with s.engine.begin() as c:
        s.source(c,'test','Synthetic','https://example.org',True)
        snap=s.snapshot(c,'test','9'*64)
        company=s.entity(c,'legal_entity','provider:1','Synthetic Co')
        person=s.entity(c,'person','provider:person','Alex Example')
        s.claim(c,person,'works_at',dict(title='CFO'),snap,'role',object_id=company,status='accepted')
        s.claim(c,company,'mail_domain','example.org',snap,'domain',status='accepted')
        def email(origin):
            return s.claim(c,person,'professional_email_candidate',
                        dict(email=ADDRESS,association_reviewed=True,origin=origin),snap,origin,
                        object_id=company,status='accepted')
        return s,email('published'),email('predicted'),person


def valid():
    return dict(input=ADDRESS,is_reachable='safe',syntax=dict(is_valid_syntax=True),
        mx=dict(accepts_mail=True),misc=dict(is_disposable=False,is_role_account=False),
        smtp=dict(can_connect_smtp=True,is_catch_all=False,is_deliverable=True,
                  has_full_inbox=False,is_disabled=False))


@pytest.mark.parametrize('status',['PROVIDER_REPORTED_VALID','CATCH_ALL','REPORTED_INVALID','INCONCLUSIVE'])
def test_local_status_and_no_automatic_exports(database,status):
    s,claim,guess,person=database
    calls=[]
    def handler(req):
        calls.append(req.url)
        assert str(req.url)==ENDPOINT and req.headers['x-reacher-secret']==SECRET
        assert json.loads(req.content)==dict(to_email=ADDRESS)
        body=valid()
        if status=='CATCH_ALL':
            body['smtp']['is_catch_all']=True
        if status=='REPORTED_INVALID':
            body['is_reachable']='invalid'
            body['smtp']['is_deliverable']=False
        if status=='INCONCLUSIVE':
            body['smtp'].pop('can_connect_smtp')
        return httpx.Response(200,stream=httpx.ByteStream(json.dumps(body).encode()))
    def run(target):
        return assess(s,target,SECRET,resolver=MX(),transport=httpx.MockTransport(handler))
    with pytest.raises(PermissionError):
        run(guess)
    assert not calls
    result=run(claim)
    assert result['mailbox']==status and result['dispatched'] and not result['independent']
    assert not run(claim)['dispatched'] and len(calls)==1
    with s.engine.begin() as c:
        receipt,cost=c.execute(text('select result_json,reserved_cents from verification_requests')).one()
        assert cost==0 and ADDRESS not in receipt and SECRET not in receipt
        s.suppress(c,person,'test')
    with pytest.raises(PermissionError):
        run(claim)


def test_failed_dispatch_cannot_be_retried(database):
    s,claim,*_=database
    calls=[]
    def redirect(req):
        calls.append(req.url)
        return httpx.Response(302,headers={'Location':'https://elsewhere.org/'})
    def run():
        return assess(s,claim,SECRET,resolver=MX(),transport=httpx.MockTransport(redirect))
    with pytest.raises(RuntimeError):
        run()
    with pytest.raises(PermissionError):
        run()
    assert len(calls)==1


def test_null_mx_and_missing_secret_do_not_dispatch(database):
    s,claim,*_=database
    resolver=SimpleNamespace(resolve=lambda *_:[SimpleNamespace(exchange='.')])
    with pytest.raises(PermissionError):
        assess(s,claim,None,resolver=resolver)
    result=assess(s,claim,SECRET,resolver=resolver,transport=httpx.MockTransport(lambda _:pytest.fail()))
    assert not result['dispatched'] and result['routing']=='NO_MAIL_SERVICE'
