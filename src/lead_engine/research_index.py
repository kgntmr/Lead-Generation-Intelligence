"""Private, expiring index of completed public research. Never stores raw search responses."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time

SCHEMA = 'research-v3'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


class ResearchIndex:
    def __init__(self, path, *, ttl=86400, clock=time.time):
        if not 1 <= ttl <= 7 * 86400:
            raise ValueError('Index lifetime must be at most seven days')
        self.path = Path(path)
        self.clock = clock
        self.ttl = ttl
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            if os.fstat(fd).st_mode & 0o077:
                raise PermissionError('Use a private index file')
        finally:
            os.close(fd)
        with self.db() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS research (key TEXT PRIMARY KEY, created INTEGER, expires INTEGER, report TEXT)')
            conn.execute('DELETE FROM research WHERE expires <= ?', (self.clock(),))

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=5)
        try:
            with c:
                c.execute('PRAGMA secure_delete=ON')
                yield c
        finally:
            c.close()

    def get(self, key):
        now = self.clock()
        with self.db() as c:
            row = c.execute('SELECT report FROM research WHERE key=? AND created<=? AND created>? AND expires>?',
                            (key, now, now - self.ttl, now)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, report):
        now = int(self.clock())
        search = report['search']
        if search and (search['failure'] or (search.get('provider')!='managed' and search['completed']!=5)):
            return
        def contains_raw(value):
            if isinstance(value, dict):
                return (bool({'profile_evidence','excerpt','role_text','evidence'} & value.keys())
                        or any(contains_raw(v) for v in value.values()))
            return isinstance(value, list) and any(contains_raw(v) for v in value)
        if contains_raw(report):
            raise ValueError('Raw excerpts cannot enter the index')
        with self.db() as c:
            c.execute('INSERT OR REPLACE INTO research VALUES (?,?,?,?)',
                      (key, now, now + self.ttl, json.dumps(report)))
