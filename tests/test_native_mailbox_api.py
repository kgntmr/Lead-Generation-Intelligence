from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest
from lead_engine import native_mailbox_api as api

TOKEN = '11' * 32
KEY = '22' * 32
STORAGE = '33' * 32
ADDRESS = 'Alice@fixture.example.org'
AUTH = {'Authorization': 'Bearer ' + TOKEN}


def signed(**changes):
    now = datetime.now(timezone.utc)
    r = dict(version=1, receipt_id='example-id', issuer_domain='fixture.example.org', address=ADDRESS,
             status='present', catch_all='unknown', checked_at=(now-timedelta(seconds=2)).isoformat(),
             expires_at=(now+timedelta(minutes=5)).isoformat())
    r.update(changes)
    r['signature'] = hmac.new(bytes.fromhex(KEY), json.dumps(r, sort_keys=True, separators=(',', ':')).encode(), hashlib.sha256).hexdigest()
    return r


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv('KW_NATIVE_API_TOKEN', TOKEN)
    monkeypatch.setenv('KW_NATIVE_STORAGE_KEY', STORAGE)
    monkeypatch.setenv('KW_NATIVE_DIRECTORY_KEYS', json.dumps({'fixture.example.org': KEY}))
    monkeypatch.setenv('KW_NATIVE_DB_PATH', str(tmp_path/'evidence.db'))
    return TestClient(api.create_app())


def post(client, receipt=None, address=ADDRESS, headers=AUTH):
    return client.post('/v1/directory-receipts/verify', json={'address': address, 'receipt': receipt or signed()}, headers=headers)


def test_ready_and_no_public_docs(client):
    assert client.get('/health').json() == {'status': 'ready'}
    assert client.get('/docs').status_code == 404


def test_authentication_required(client):
    assert post(client, headers={}).status_code == 401
    assert post(client, headers={'Authorization': 'Bearer wrong'}).status_code == 401


def test_signed_valid_receipt(client):
    r = post(client)
    assert r.status_code == 200
    assert r.json()['mailbox_status'] == 'directory_reports_present'
    assert r.json()['deliverability'] == 'unknown'
    assert r.headers['Cache-Control'] == 'no-store'
    assert ADDRESS not in r.text


def test_tampering_and_cross_domain(client):
    r = signed(); r['status'] = 'absent'
    assert post(client, r).status_code == 422
    assert post(client, address='other@example.org').status_code == 422
    assert post(client, signed(issuer_domain='other.example.org')).status_code == 422


def test_replay_and_conflict(client):
    receipt = signed()
    assert post(client, receipt).status_code == 200
    assert post(client, receipt).status_code == 200
    assert post(client, signed(status='absent')).status_code == 409


def test_persistent_rate_limit(client, monkeypatch):
    monkeypatch.setattr(api, 'DAILY_LIMIT', 2)
    receipt = signed()
    assert post(client, receipt).status_code == 200
    assert post(TestClient(api.create_app()), receipt).status_code == 200
    assert post(client, receipt).status_code == 429


def test_no_raw_contact_or_secret_in_database(client, monkeypatch):
    assert post(client).status_code == 200
    import os
    raw = open(os.environ['KW_NATIVE_DB_PATH'], 'rb').read()
    assert ADDRESS.encode() not in raw
    assert KEY.encode() not in raw
    assert TOKEN.encode() not in raw


def test_body_limits_and_wrong_media(client):
    assert client.post('/v1/directory-receipts/verify', content=b'x' * 9000, headers={**AUTH, 'Content-Type': 'application/json'}).status_code == 413
    assert client.post('/v1/directory-receipts/verify', content='x', headers=AUTH).status_code == 415
    assert client.post('/v1/directory-receipts/verify', content='not JSON', headers={**AUTH, 'Content-Type': 'application/json'}).status_code == 422


def test_no_keys_fail_closed(client, monkeypatch):
    monkeypatch.delenv('KW_NATIVE_DIRECTORY_KEYS')
    with pytest.raises(ValueError): api.create_app()


def test_duplicate_secrets_fail_closed(client, monkeypatch):
    monkeypatch.setenv('KW_NATIVE_STORAGE_KEY', TOKEN)
    with pytest.raises(ValueError): api.create_app()


def test_expired_attestation_rejected(client):
    now = datetime.now(timezone.utc)
    assert post(client, signed(checked_at=(now-timedelta(minutes=2)).isoformat(), expires_at=(now-timedelta(minutes=1)).isoformat())).status_code == 422


def test_storage_failure_is_not_success(client, monkeypatch):
    def fail(*args): raise sqlite3.OperationalError('unavailable')
    monkeypatch.setattr(api, '_reserve', fail)
    assert post(client).status_code == 503
