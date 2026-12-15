"""Offline Reacher 0.11 receipt interpretation. No provider, DNS or SMTP requests."""
from datetime import datetime, timedelta, timezone
from .email_patterns import business_email


def interpret(address, receipt, routing, *, now=None):
    """Report what a supplied result says, with no automatic review or delivery claim."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(receipt, dict) or not isinstance(receipt.get('result'),dict):
        return 'INCONCLUSIVE'
    data = receipt['result']
    if data.get('input') != address or routing != 'MX_PRESENT':
        return 'INCONCLUSIVE'
    try:
        checked = datetime.fromisoformat(receipt['checked_at'])
        if not timedelta(0) <= now - checked <= timedelta(days=30):
            return 'INCONCLUSIVE'
    except (ValueError, KeyError, TypeError):
        return 'INCONCLUSIVE'
    smtp, mx, syntax, misc = (data.get(key) for key in ('smtp','mx','syntax','misc'))
    if not all(isinstance(d, dict) for d in (smtp, mx, syntax, misc)):
        return 'INCONCLUSIVE'
    if (syntax.get('is_valid_syntax') is not True or mx.get('accepts_mail') is not True
            or smtp.get('can_connect_smtp') is not True):
        return 'INCONCLUSIVE'
    if smtp.get('is_catch_all') is True:
        return 'CATCH_ALL'
    if smtp.get('is_catch_all') is not False:
        return 'INCONCLUSIVE'
    if data.get('is_reachable') == 'invalid' and smtp.get('is_deliverable') is False:
        return 'REPORTED_INVALID'
    if (data.get('is_reachable') == 'safe' and smtp.get('is_deliverable') is True
            and smtp.get('has_full_inbox') is False and smtp.get('is_disabled') is False
            and misc.get('is_disposable') is False and misc.get('is_role_account') is False):
        return 'PROVIDER_REPORTED_VALID'
    return 'INCONCLUSIVE'


def attach(report, receipts):
    """Apply receipts only to published work addresses; hypotheses remain untested."""
    if not isinstance(receipts, list) or len(receipts)>100:
        raise ValueError('Expected up to 100 Reacher receipts')
    evidence = {}
    for entry in receipts:
        if not isinstance(entry,dict) or not isinstance(entry.get('result'),dict):
            raise ValueError('Invalid receipt')
        addr = business_email(entry['result'].get('input'),report['domain'])
        if not addr or addr in evidence:
            raise ValueError('Unexpected domain, address or duplicate receipt')
        evidence[addr] = entry
    for row in report['rows']:
        address = row['contact_email_address']
        if address and address in evidence:
            row['mailbox'] = interpret(address, evidence[address],row['routing'])
            row['mailbox_source'] = 'reacher_import'
            row['mailbox_checked_at'] = evidence[address].get('checked_at')
            if row['mailbox'] == 'REPORTED_INVALID':
                row['contact_email_address'] = ''
                row['email_origin'] = 'withheld_invalid'
    report['rows'] = [r for r in report['rows'] if r['contact_linkedin_profile_url']
                      or r['contact_email_address'] or r['contact_phone_number']]
