from unittest.mock import Mock
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from lead_engine.native_email_check import attach, assess, Quota


def test_assessment_is_not_mailbox_verification():
    routing = Mock(return_value={'status': 'MAIL_ROUTING_PRESENT', 'checked_at': 'fixture'})
    result = assess('Alice@example.org', routing)
    assert result['routing'] == 'MAIL_ROUTING_PRESENT'
    assert result['mailbox'] == 'NOT_CHECKED' and result['verified'] is False
    assert result['cost_cents'] == 0 and 'Alice' not in str(result)
    routing.assert_called_once_with('example.org', enabled=True, retries=0)


def test_invalid_or_nonpublic_never_queries_dns():
    routing = Mock()
    for value in ('invalid', 'name@host.internal', 'a@host.test', 'a..b@example.org'):
        assert assess(value, routing)['syntax'] == 'invalid'
    routing.assert_not_called()


def test_negative_or_unknown_dns_never_validates_mailbox():
    for status in ('NO_MAIL_SERVICE', 'DOMAIN_NOT_FOUND', 'DNS_CHECK_BLOCKED', 'unexpected'):
        result = assess('test@example.org', lambda *a, **k: {'status': status})
        assert result['verified'] is False and result['mailbox'] == 'NOT_CHECKED'


def test_owner_auth_quota_and_bounded_input():
    app = FastAPI()
    def owner(authorization: str = Header('')):
        if authorization != 'Bearer fixture':
            raise HTTPException(403)
        return {'roles': ['owner']}
    routing = Mock(return_value={'status': 'MAIL_ROUTING_PRESENT'})
    attach(app, owner, routing_check=routing, quota=Quota(limit=3))
    client = TestClient(app)
    path = '/v1/native-email-check'
    headers = {'Authorization': 'Bearer fixture'}
    assert client.post(path, json={'address': 'test@example.org'}).status_code == 403
    assert client.post(path, json={'address': ['test@example.org']}, headers=headers).status_code == 422
    assert client.post(path, content=b'x' * 1025, headers={**headers, 'Content-Type': 'application/json'}).status_code == 413
    assert client.post(path, json={'address': 'test@example.org'}, headers=headers).status_code == 200
    assert client.post(path, json={'address': 'test@example.org'}, headers=headers).status_code == 429
    routing.assert_called_once()
