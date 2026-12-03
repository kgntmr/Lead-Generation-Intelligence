from datetime import datetime,timedelta,timezone
import pytest
from sqlalchemy import text
from alembic import command
from alembic.config import Config
from lead_engine.store import Store
from lead_engine.independent import Approval, normalize_response,verify_once

def test_provider_uncertainty():
    a='alex@example.org'
    good={'address':a,'status':'valid','catchall_domain':False,'sub_status':''}
    assert normalize_response(good,a)['mailbox']=='provider_reports_valid'
    assert not normalize_response(good,a)['independent']
    for catch in (True,None):
        assert normalize_response({**good,'catchall_domain':catch},a)['mailbox']!='provider_reports_valid'
    assert normalize_response({**good,'status':'catch-all'},a)['mailbox']=='catch_all_unknown_mailbox'
    with pytest.raises(ValueError):normalize_response({**good,'address':'different@example.org'},a)

def test_provider_budget_and_replay(monkeypatch,tmp_path):
    url='sqlite:///'+str(tmp_path/'provider.db')
    monkeypatch.setenv('KW_DATABASE_URL',url);command.upgrade(Config('alembic.ini'),'head')
    s=Store(url,create_schema=False)
    with s.engine.begin() as c:
        s.source(c,'test','Synthetic','https://example.org',True)
        snap=s.snapshot(c,'test','9'*64)
        company=s.entity(c,'legal_entity','provider:1','Synthetic Co')
        person=s.entity(c,'person','provider:person','Alex Synthetic')
        s.claim(c,person,'works_at',{},snap,'role',object_id=company,status='accepted')
        s.claim(c,company,'mail_domain','example.org',snap,'domain',status='accepted')
        cl=s.claim(c,person,'professional_email_candidate',{'email':'alex@example.org'},snap,'email',object_id=company,status='accepted')
    expiry=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    def policy(version='v1',enabled=True):return Approval(version,'synthetic','test-dpa',expiry,1,1,1,enabled,True,('alex@example.org',))
    called=[]
    def mock(a,k):called.append(a);return {'address':a,'status':'valid','catchall_domain':False,'sub_status':''}
    with pytest.raises(PermissionError):verify_once(s,cl,policy(enabled=False),transport=mock)
    assert not called
    assert verify_once(s,cl,policy(),transport=mock)['mailbox']=='provider_reports_valid'
    assert verify_once(s,cl,policy(),transport=mock)['mode']=='contract'
    assert len(called)==1
    def fail(a,k):raise TimeoutError()
    with pytest.raises(RuntimeError):verify_once(s,cl,policy('v2'),transport=fail)
    with pytest.raises(PermissionError):verify_once(s,cl,policy('v2'),transport=mock)
    with s.engine.begin() as c:
        assert c.execute(text("SELECT COUNT(*) FROM verification_requests WHERE state='review_required'")).scalar_one()==1
        s.suppress(c,person,'test')
    with pytest.raises(PermissionError):verify_once(s,cl,policy('v3'),transport=mock)
