"""Private API for already-authorised directory attestations, not a mail probe.

All trust material is provisioned out of band. No network or send operations.
One instance on a persistent private SQLite volume; a global transactional
quota applies across processes sharing that database.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from .native_mailbox import canonical_address, verify_directory_receipt

MAX_BODY = 8192
DAILY_LIMIT = 100


def _secret(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise ValueError('Missing or invalid private configuration')
    return bytes.fromhex(value)


def _connect(path):
    c = sqlite3.connect(path, timeout=3, isolation_level=None)
    c.execute('PRAGMA busy_timeout=3000')
    return c


def _initialize(path):
    if not path.is_absolute() or not path.parent.is_dir() or path.is_symlink():
        raise ValueError('Persistent private database path required')
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    if path.stat().st_mode & 0o077:
        raise ValueError('Database permissions must be private')
    with closing(_connect(path)) as c:
        c.execute('CREATE TABLE IF NOT EXISTS quota(day TEXT PRIMARY KEY, used INTEGER NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, digest TEXT NOT NULL, expires INTEGER NOT NULL)')


def _reserve(path, now):
    day = now.date().isoformat()
    with closing(_connect(path)) as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM quota WHERE day < ?', (day,))
        c.execute('DELETE FROM receipts WHERE expires <= ?', (int(now.timestamp()),))
        row = c.execute('SELECT used FROM quota WHERE day=?', (day,)).fetchone()
        if row and row[0] >= DAILY_LIMIT:
            c.rollback()
            return False
        c.execute('INSERT INTO quota(day,used) VALUES (?,1) ON CONFLICT(day) DO UPDATE SET used=used+1', (day,))
        c.commit()
        return True


def _record(path, key, domain, receipt, result):
    def digest(value):
        return hmac.new(key, value.encode('utf-8'), hashlib.sha256).hexdigest()
    ident = digest('id:' + domain + ':' + receipt['receipt_id'])
    fingerprint = digest('body:' + json.dumps(receipt, sort_keys=True, separators=(',', ':')))
    expires = int(datetime.fromisoformat(result['expires_at']).timestamp())
    with closing(_connect(path)) as c:
        c.execute('BEGIN IMMEDIATE')
        old = c.execute('SELECT digest FROM receipts WHERE id=?', (ident,)).fetchone()
        if old and not hmac.compare_digest(old[0], fingerprint):
            c.rollback()
            return False
        c.execute('INSERT OR IGNORE INTO receipts(id,digest,expires) VALUES (?,?,?)', (ident, fingerprint, expires))
        c.commit()
        return True


def create_app():
    token = _secret(os.environ.get('KW_NATIVE_API_TOKEN'))
    storage_key = _secret(os.environ.get('KW_NATIVE_STORAGE_KEY'))
    raw = json.loads(os.environ.get('KW_NATIVE_DIRECTORY_KEYS', '{}'))
    if not isinstance(raw, dict) or not 1 <= len(raw) <= 100:
        raise ValueError('At least one independently authorised directory key is required')
    keys = {}
    for domain, value in raw.items():
        if canonical_address('test@' + domain) != 'test@' + domain:
            raise ValueError('Canonical issuer domain required')
        keys[domain] = _secret(value)
    if len(set([token, storage_key, *keys.values()])) != len(keys) + 2:
        raise ValueError('Trust keys must be distinct')
    path = Path(os.environ.get('KW_NATIVE_DB_PATH', ''))
    _initialize(path)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def reply(status, body):
        return JSONResponse(body, status_code=status, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.get('/health')
    def health():
        try:
            with closing(_connect(path)) as c:
                c.execute('SELECT used FROM quota LIMIT 1').fetchone()
            return reply(200, {'status': 'ready'})
        except sqlite3.Error:
            return reply(503, {'status': 'unavailable'})

    @app.post('/v1/directory-receipts/verify')
    async def verify(request: Request):
        supplied = request.headers.get('authorization', '')
        if not hmac.compare_digest(supplied.encode('utf-8'), b'Bearer ' + token.hex().encode('ascii')):
            return reply(401, {'error': 'authentication_required'})
        now = datetime.now(timezone.utc)
        try:
            if not await run_in_threadpool(_reserve, path, now):
                return reply(429, {'error': 'daily_limit_reached'})
        except sqlite3.Error:
            return reply(503, {'error': 'storage_unavailable'})
        if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
            return reply(415, {'error': 'json_required'})
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BODY:
                return reply(413, {'error': 'request_too_large'})
            data.extend(chunk)
        try:
            body = json.loads(data)
            if not isinstance(body, dict) or set(body) != {'address', 'receipt'}:
                raise ValueError('Invalid request')
            address = canonical_address(body['address'])
            receipt = body['receipt']
            result = verify_directory_receipt(receipt, expected_address=address, trusted_keys=keys, now=now)
        except (ValueError, TypeError, KeyError, PermissionError, RecursionError, OverflowError):
            return reply(422, {'error': 'untrusted_or_invalid_receipt'})
        try:
            if not await run_in_threadpool(_record, path, storage_key, address.rsplit('@', 1)[1], receipt, result):
                return reply(409, {'error': 'receipt_conflict'})
        except sqlite3.Error:
            return reply(503, {'error': 'storage_unavailable'})
        return reply(200, result)

    return app
