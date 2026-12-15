from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import pytest
from lead_engine.native_mailbox import canonical_address, classify_delivery, verify_directory_receipt

NOW = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
KEY = b'k' * 32
ADDRESS = 'Test.Person@example.org'
MSG = '<synthetic-message@example.org>'


def sign(**changes):
    r = dict(version=1, receipt_id='fixture-1', issuer_domain='example.org',
             address=ADDRESS, status='present', catch_all='unknown',
             checked_at=(NOW - timedelta(minutes=5)).isoformat(),
             expires_at=(NOW + timedelta(hours=1)).isoformat())
    r.update(changes)
    r['signature'] = hmac.new(KEY, json.dumps(r, ensure_ascii=True, separators=(',', ':'),
                                              sort_keys=True).encode('ascii'), hashlib.sha256).hexdigest()
    return r


def verify(r, address=ADDRESS, keys=None):
    return verify_directory_receipt(r, expected_address=address,
                                    trusted_keys={'example.org': KEY} if keys is None else keys, now=NOW)


def test_exact_receipt_verifies_directory_not_delivery():
    result = verify(sign())
    assert result['mailbox_status'] == 'directory_reports_present'
    assert result['deliverability'] == 'unknown'
    assert not result['identity_verified']
    assert ADDRESS not in str(result)


@pytest.mark.parametrize('status', ['absent', 'unknown'])
def test_other_directory_states(status):
    assert verify(sign(status=status))['mailbox_status'] == 'directory_reports_' + status


def test_catchall_never_implies_delivery():
    assert verify(sign(catch_all='yes'))['deliverability'] == 'unknown'


@pytest.mark.parametrize('change', [
    {'issuer_domain': 'elsewhere.org'}, {'address': 'different@example.org'},
    {'checked_at': (NOW + timedelta(minutes=1)).isoformat()},
    {'expires_at': NOW.isoformat()},
    {'expires_at': (NOW + timedelta(days=2)).isoformat()},
])
def test_boundaries_fail_closed(change):
    with pytest.raises(PermissionError):
        verify(sign(**change))


@pytest.mark.parametrize('keys', [{}, {'example.org': b'short'}, {'example.org': b'z' * 32}])
def test_untrusted_or_wrong_key(keys):
    with pytest.raises(PermissionError):
        verify(sign(), keys=keys)


def test_tampering_and_missing_fields():
    r = sign(); r['status'] = 'absent'
    with pytest.raises(PermissionError): verify(r)
    r = sign(); del r['signature']
    with pytest.raises(ValueError): verify(r)
    r = sign(); r['extra'] = 'bad'
    with pytest.raises(ValueError): verify(r)


def test_case_sensitive_local_and_domain_normalisation():
    assert canonical_address('Test.Person@EXAMPLE.ORG') == ADDRESS
    with pytest.raises(PermissionError): verify(sign(), address=ADDRESS.lower())


@pytest.mark.parametrize('address', ['bad', 'x..y@example.org', 'x@example', 'x\n@example.org', 'x@127.0.0.1'])
def test_invalid_addresses(address):
    with pytest.raises(ValueError): canonical_address(address)


def dsn(action='failed', status='5.1.1', **changes):
    e = dict(kind='dsn', authenticated=True, original_message_id=MSG, recipient=ADDRESS,
             action=action, status=status)
    e.update(changes)
    return e


def outcome(*events):
    return classify_delivery(expected_message_id=MSG, expected_address=ADDRESS, events=list(events))


def test_no_bounce_is_unknown():
    assert outcome()['delivery_status'] == 'unknown_no_correlated_evidence'
    assert not outcome()['mailbox_verified']


@pytest.mark.parametrize('event', [dsn(authenticated=False), dsn(original_message_id='<other@example.org>'),
                                  dsn(recipient='other@example.org'), dsn(action='failed', status='2.0.0')])
def test_untrusted_or_uncorrelated_event_ignored(event):
    assert outcome(event)['delivery_status'] == 'unknown_no_correlated_evidence'


@pytest.mark.parametrize(('event', 'expected'), [(dsn(), 'recipient_rejected'),
    (dsn(status='5.7.1'), 'delivery_failed'), (dsn('delayed', '4.2.0'), 'deferred'),
    (dsn('delivered', '2.0.0'), 'reported_delivered')])
def test_transport_statuses(event, expected):
    result = outcome(event)
    assert result['delivery_status'] == expected
    assert not result['mailbox_verified']


def test_reply_requires_same_sender():
    e = dict(kind='reply', authenticated=True, original_message_id=MSG, recipient=ADDRESS, sender=ADDRESS)
    assert outcome(e)['delivery_status'] == 'direct_reply_observed'
    assert not outcome(e)['identity_verified']
    e['sender'] = 'forwarder@example.org'
    assert outcome(e)['delivery_status'] == 'unknown_no_correlated_evidence'


def test_conflicting_observations_are_not_success():
    assert outcome(dsn(), dsn('delivered', '2.0.0'))['delivery_status'] == 'conflicting_observations'
