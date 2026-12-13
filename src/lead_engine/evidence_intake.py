"""R04/A5: reviewer intake of free qualification evidence (D1 = free-only, strict).

Accepted source grades are filed accounts, business press stating a fiscal
year, or the company's own dated statement. Vendor/aggregator estimates are
rejected outright: R03 measured up to 80x disagreement between them, so they
may order a work queue but can never qualify an account.

An explicit "turnover unavailable" record (abridged accounts, unlimited
company) is allowed so the account stays provisional with a precise reason
instead of an unexplained gap.
"""
from datetime import date

GRADES={'filed_accounts','press_stated_fy','company_statement'}
REJECTED_GRADES={'vendor_estimate','aggregator','directory_estimate','modelled'}
UNAVAILABLE={'abridged_accounts','unlimited_no_accounts','no_public_source'}
SCOPES={'legal_entity','group','unknown'}

def validate(record):
    if not isinstance(record,dict):raise ValueError('Evidence must be an object')
    grade=record.get('source_grade')
    if grade in REJECTED_GRADES:raise ValueError('Vendor or aggregator estimates are not qualification evidence')
    if grade not in GRADES:raise ValueError('source_grade must be one of '+', '.join(sorted(GRADES)))
    if not str(record.get('source_url','')).startswith('https://'):raise ValueError('HTTPS source_url required')
    if record.get('turnover_unavailable') is not None:
        if record['turnover_unavailable'] not in UNAVAILABLE:raise ValueError('Unknown turnover_unavailable reason')
        if 'turnover_eur' in record:raise ValueError('Do not combine a turnover value with turnover_unavailable')
    for f in ('period_end','headcount_date'):
        if f in record:
            try:
                if date.fromisoformat(record[f])>date.today():raise ValueError(f+' is in the future')
            except TypeError:raise ValueError(f+' must be an ISO date') from None
    for f in ('scope','employee_scope'):
        if f in record and record[f] not in SCOPES:raise ValueError(f+' must be one of '+', '.join(sorted(SCOPES)))
    if grade=='press_stated_fy' and 'turnover_eur' in record and 'period_end' not in record:
        raise ValueError('Press turnover needs the stated fiscal period_end')
    return dict(record)
