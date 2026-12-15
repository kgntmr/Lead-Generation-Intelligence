"""Native mailbox evidence, separate from the D2 production verifier.

No network, no SMTP, no guessing, and no outbound messages. Directory keys
are provisioned out of band from authorised domain operators. A caller-supplied
key or an unsigned claim is not evidence. The result is deliberately NOT a
production provider_reports_valid receipt.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
from typing import Mapping

MAX_AGE = timedelta(hours=24)
_FIELDS = {"version", "receipt_id", "issuer_domain", "address", "status",
           "catch_all", "checked_at", "expires_at", "signature"}
_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*\Z")
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\Z")


def canonical_address(value: str) -> str:
    """Strict ASCII dot-atom subset; preserve potentially case-sensitive local part."""
    if not isinstance(value, str) or not value.isascii() or len(value) > 254 or value.count('@') != 1:
        raise ValueError('Unsupported address')
    local, domain = value.rsplit('@', 1)
    domain = domain.lower()
    if len(local) > 64 or not _LOCAL.fullmatch(local) or not _DOMAIN.fullmatch(domain):
        raise ValueError('Unsupported address')
    return local + '@' + domain


def _timestamp(value: str) -> datetime:
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('Invalid timestamp')
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError('Timezone required')
    return dt.astimezone(timezone.utc)


def _payload(receipt: Mapping) -> bytes:
    return json.dumps({k: receipt[k] for k in sorted(_FIELDS - {'signature'})},
                      ensure_ascii=True, separators=(',', ':'), sort_keys=True).encode('ascii')


def verify_directory_receipt(receipt: Mapping, *, expected_address: str,
                             trusted_keys: Mapping[str, bytes], now: datetime | None = None) -> dict:
    """Validate an exact, fresh, domain-authorised HMAC attestation.

    trusted_keys is private operator configuration, never request data. Each key
    must belong to a domain administrator whose authority was verified separately.
    Invalid, mismatched and stale receipts fail closed. No deliverability or
    person-identity assertion is made, even for an authenticated active mailbox.
    """
    target = canonical_address(expected_address)
    domain = target.rsplit('@', 1)[1]
    if not isinstance(receipt, Mapping) or set(receipt) != _FIELDS:
        raise ValueError('Invalid receipt fields')
    if type(receipt['version']) is not int or receipt['version'] != 1:
        raise ValueError('Unsupported receipt version')
    if not isinstance(receipt['receipt_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', receipt['receipt_id']):
        raise ValueError('Invalid receipt ID')
    if receipt['issuer_domain'] != domain or canonical_address(receipt['address']) != target:
        raise PermissionError('Receipt does not match the requested mailbox/domain')
    key = trusted_keys.get(domain)
    if not isinstance(key, bytes) or len(key) < 32:
        raise PermissionError('No authorised domain key')
    signature = receipt['signature']
    if not isinstance(signature, str) or not re.fullmatch(r'[0-9a-f]{64}', signature):
        raise PermissionError('Invalid receipt signature')
    if not isinstance(receipt['status'], str) or receipt['status'] not in {'present', 'absent', 'unknown'}:
        raise ValueError('Unknown directory status')
    if not isinstance(receipt['catch_all'], str) or receipt['catch_all'] not in {'yes', 'no', 'unknown'}:
        raise ValueError('Unknown catch-all status')
    if not hmac.compare_digest(signature, hmac.new(key, _payload(receipt), hashlib.sha256).hexdigest()):
        raise PermissionError('Invalid receipt signature')
    moment = now if now is not None else datetime.now(timezone.utc)
    if moment.tzinfo is None:
        raise ValueError('Timezone required')
    checked = _timestamp(receipt['checked_at'])
    expires = _timestamp(receipt['expires_at'])
    if not checked <= moment < expires <= checked + MAX_AGE:
        raise PermissionError('Receipt expired, future-dated or too long-lived')
    return {'mailbox_status': 'directory_reports_' + receipt['status'],
            'catch_all': receipt['catch_all'], 'deliverability': 'unknown',
            'identity_verified': False, 'receipt_id': receipt['receipt_id'],
            'checked_at': checked.isoformat(), 'expires_at': expires.isoformat(),
            'mode': 'authorised_directory_attestation'}


def classify_delivery(*, expected_message_id: str, expected_address: str,
                      events: list[Mapping]) -> dict:
    """Classify already authenticated/correlated transport observations.

    This is not a raw-email parser. Only a trusted mailbox adapter may supply
    authenticated=True after verifying message provenance. Neither arbitrary
    JSON nor a user's own sent copy is authoritative. Never use as a send gate.
    """
    target = canonical_address(expected_address)
    if not isinstance(expected_message_id, str) or not re.fullmatch(r'<[^<>\s]{1,250}>', expected_message_id):
        raise ValueError('Expected exact Internet Message-ID')
    if not isinstance(events, list) or len(events) > 100:
        raise ValueError('Observation limit exceeded')
    outcomes = set()
    for event in events:
        if not isinstance(event, Mapping) or event.get('authenticated') is not True:
            continue
        if event.get('original_message_id') != expected_message_id:
            continue
        try:
            if canonical_address(event.get('recipient')) != target:
                continue
        except ValueError:
            continue
        if event.get('kind') == 'reply':
            try:
                if canonical_address(event.get('sender')) == target:
                    outcomes.add('direct_reply_observed')
            except ValueError:
                pass
        elif event.get('kind') == 'dsn':
            code, action = event.get('status'), event.get('action')
            if not isinstance(code, str) or not re.fullmatch(r'[245]\.\d{1,3}\.\d{1,3}', code):
                continue
            if action == 'failed' and code.startswith('5.'):
                outcomes.add('recipient_rejected' if code == '5.1.1' else 'delivery_failed')
            elif action == 'delayed' and code.startswith('4.'):
                outcomes.add('deferred')
            elif action == 'delivered' and code.startswith('2.'):
                outcomes.add('reported_delivered')
    negative = outcomes & {'recipient_rejected', 'delivery_failed'}
    positive = outcomes & {'direct_reply_observed', 'reported_delivered'}
    if negative and positive:
        state = 'conflicting_observations'
    elif 'recipient_rejected' in negative:
        state = 'recipient_rejected'
    elif negative:
        state = 'delivery_failed'
    elif 'direct_reply_observed' in positive:
        state = 'direct_reply_observed'
    elif positive:
        state = 'reported_delivered'
    elif 'deferred' in outcomes:
        state = 'deferred'
    else:
        state = 'unknown_no_correlated_evidence'
    return {'delivery_status': state, 'mailbox_verified': False,
            'identity_verified': False, 'observations': sorted(outcomes)}
