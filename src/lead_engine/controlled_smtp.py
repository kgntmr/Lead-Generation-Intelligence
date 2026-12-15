"""One-recipient SMTP diagnostic for an explicitly authorised mail server.

Not a prospect finder. No MX discovery, generated candidates, catch-all
probes, retries, message bodies, or public API. The operator's approval is
private configuration, not request data. The receiving server operator must
have authorised the diagnostic. SMTP acceptance is not identity or delivery.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
import smtplib
import ssl
from .native_mailbox import canonical_address


@dataclass(frozen=True)
class Approval:
    host: str
    sender: str
    recipient: str
    permission_ref: str
    expires_at: datetime

    def validate(self, now):
        if not isinstance(self.host, str) or not re.fullmatch(
            r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', self.host
        ) or len(self.host) > 253:
            raise PermissionError('Authorised mail host required')
        if not isinstance(self.permission_ref, str) or not self.permission_ref.strip():
            raise PermissionError('Receiving operator permission required')
        if self.expires_at.tzinfo is None or now.tzinfo is None or self.expires_at <= now:
            raise PermissionError('Approval expired or invalid')
        canonical_address(self.sender)
        canonical_address(self.recipient)


def _status(code, reply):
    enhanced = re.match(rb'^\s*([245]\.\d{1,3}\.\d{1,3})(?:\s|$)', reply)
    detail = enhanced.group(1).decode('ascii') if enhanced else None
    if code in {250, 251, 252}:
        state = 'accepted_unconfirmed'
    elif code == 550 and detail == '5.1.1':
        state = 'recipient_rejected'
    elif 400 <= code < 500:
        state = 'temporary_failure'
    elif 500 <= code < 600:
        state = 'policy_or_other_rejection'
    else:
        state = 'unknown'
    return {'state': state, 'smtp_code': code, 'enhanced_status': detail,
            'mailbox_verified': False, 'deliverability': 'unknown'}


def _transaction(client, approval):
    code, reply = client.mail(canonical_address(approval.sender))
    if code != 250:
        return {'state': 'sender_not_accepted', 'smtp_code': code,
                'enhanced_status': None, 'mailbox_verified': False, 'deliverability': 'unknown'}
    try:
        return _status(*client.rcpt(canonical_address(approval.recipient)))
    finally:
        # Never submit DATA. Closing without RSET also discards the transaction.
        try:
            client.rset()
        except (OSError, smtplib.SMTPException):
            pass


def check(approval, *, live=False):
    """Operator-only single diagnostic, disabled unless explicitly enabled.

    Uses verified STARTTLS, a fixed authorised server and one exact recipient.
    Caller must not construct Approval from untrusted input. No other domain
    or candidate may be selected by the request. No automatic retry.
    """
    if live is not True:
        raise PermissionError('Explicit live approval required')
    approval.validate(datetime.now(timezone.utc))
    try:
        with smtplib.SMTP(approval.host, 25, timeout=5) as client:
            code, _ = client.ehlo()
            if code != 250 or not client.has_extn('starttls'):
                return _unavailable('tls_unavailable')
            client.starttls(context=ssl.create_default_context())
            if client.ehlo()[0] != 250:
                return _unavailable('greeting_failed')
            approval.validate(datetime.now(timezone.utc))
            return _transaction(client, approval)
    except (OSError, smtplib.SMTPException):
        return _unavailable('transport_unavailable')


def _unavailable(state):
    return {'state': state, 'smtp_code': None, 'enhanced_status': None,
            'mailbox_verified': False, 'deliverability': 'unknown'}
