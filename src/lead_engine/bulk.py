"""Bounded bulk writes with deterministic v0.2 identity/claim compatibility."""
import json
from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .store import entities, claims, snapshots, sources, suppressions, key, legal_name


def lock_import(c):
    if c.dialect.name == 'postgresql':
        c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
        # Suppression inserts take the same transaction lock via the v0.3 trigger.
    elif c.dialect.name == 'sqlite':
        c.exec_driver_sql('BEGIN IMMEDIATE')
    else:
        raise RuntimeError('Unsupported database')


def write_batch(c, table, rows):
    if not rows:
        return
    if table not in (entities, claims):
        raise ValueError('Unsupported bulk table')
    rows = list({r['id']: r for r in reversed(rows)}.values())[::-1]
    if c.dialect.name == 'sqlite':
        c.execute(sqlite_insert(table).on_conflict_do_nothing(index_elements=['id']), rows)
        return
    if c.dialect.name != 'postgresql':
        raise RuntimeError('Unsupported database')
    # All identifiers derive from fixed SQLAlchemy metadata, not input data.
    cols = list(rows[0]); names = ','.join(cols)
    stage = '_kw_stage_' + table.name
    c.exec_driver_sql(f'CREATE TEMP TABLE IF NOT EXISTS {stage} (LIKE {table.name}) ON COMMIT DROP')
    c.exec_driver_sql(f'TRUNCATE {stage}')
    with c.connection.driver_connection.cursor() as cur:
        with cur.copy(f'COPY {stage} ({names}) FROM STDIN') as cp:
            for row in rows:
                cp.write_row(tuple(row[k] for k in cols))
    c.exec_driver_sql(f'INSERT INTO {table.name} ({names}) SELECT {names} FROM {stage} ON CONFLICT (id) DO NOTHING')


class Batch:
    def __init__(self, c, snapshot, limit=1000):
        self.c, self.snapshot, self.limit = c, snapshot, limit
        self.blocked = set(c.execute(select(suppressions.c.entity_id)).scalars())
        r = c.execute(select(snapshots.c.retrieved_at, sources.c.origin_family).join(sources, snapshots.c.source_id == sources.c.id).where(snapshots.c.id == snapshot)).one()
        self.observed, self.family = r
        self.entity_rows, self.claim_rows = [], []

    def entity(self, kind, native_id, label):
        ident = key(kind, native_id)
        if ident not in self.blocked:
            self.entity_rows.append(dict(id=ident, kind=kind, native_id=native_id, label=label, name_key=legal_name(label)))
        return ident

    def claim(self, subject, predicate, value, locator, object_id=None):
        if subject in self.blocked or object_id in self.blocked:
            return False
        self.claim_rows.append(dict(id=key('claim',[subject,predicate,value,object_id,self.snapshot,locator,None,None]), subject_id=subject, predicate=predicate, object_id=object_id, value_json=json.dumps(value,ensure_ascii=False,sort_keys=True),snapshot_id=self.snapshot,locator=locator,origin_family=self.family,observed_at=self.observed,valid_from=None,valid_to=None,status='observed',origin_status='observed',reviewed_at=None,supersedes_id=None))
        if len(self.claim_rows) >= self.limit:
            self.flush()
        return True

    def flush(self):
        write_batch(self.c, entities, self.entity_rows)
        write_batch(self.c, claims, self.claim_rows)
        self.entity_rows.clear(); self.claim_rows.clear()
