"""Owner-only, free syntax and mail-routing diagnostic. Never probes mailboxes."""
from collections import deque
from threading import Lock
from time import monotonic
import json
from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from .native_mailbox import canonical_address


class Quota:
    def __init__(self, limit=60, window=3600):
        self.limit, self.window = limit, window
        self.events = deque()
        self.lock = Lock()

    def reserve(self):
        with self.lock:
            now = monotonic()
            while self.events and self.events[0] <= now - self.window:
                self.events.popleft()
            if len(self.events) >= self.limit:
                return False
            self.events.append(now)
            return True


def assess(address, routing_check):
    result = {'syntax': 'invalid', 'domain': None, 'routing': 'NOT_CHECKED',
              'mailbox': 'NOT_CHECKED', 'catch_all': 'unknown', 'verified': False,
              'cost_cents': 0, 'method': 'native_syntax_and_dns'}
    try:
        domain = canonical_address(address).rsplit('@', 1)[1]
        if domain.endswith(('.local', '.internal', '.localhost', '.invalid', '.onion', '.test')):
            raise ValueError('Non-public domain')
    except (ValueError, TypeError):
        return result
    result.update(syntax='valid', domain=domain)
    try:
        record = routing_check(domain, enabled=True, retries=0)
        state = record.get('status')
        if state not in {'MAIL_ROUTING_PRESENT', 'NO_MAIL_SERVICE', 'DOMAIN_NOT_FOUND',
                         'DNS_TEMPORARY_FAILURE', 'DNS_CHECK_BLOCKED', 'NOT_CHECKED'}:
            state = 'DNS_TEMPORARY_FAILURE'
        result.update(routing=state, checked_at=record.get('checked_at'))
    except (ValueError, OSError, TimeoutError):
        result.update(routing='DNS_TEMPORARY_FAILURE')
    return result


def attach(app, owner, *, routing_check=None, quota=None):
    if routing_check is None:
        from .mail_routing import check
        routing_check = check
    if quota is None:
        quota = Quota()

    @app.post('/v1/native-email-check')
    async def email_check(request: Request, u=Depends(owner)):
        if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
            raise HTTPException(415, 'JSON required')
        if not quota.reserve():
            raise HTTPException(429, 'Native email check limit reached')
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 1024:
                raise HTTPException(413, 'Request too large')
            raw.extend(part)
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or set(payload) != {'address'} or not isinstance(payload['address'], str):
                raise ValueError('Invalid payload')
        except (ValueError, RecursionError):
            raise HTTPException(422, 'One email address required') from None
        return await run_in_threadpool(assess, payload['address'], routing_check)
