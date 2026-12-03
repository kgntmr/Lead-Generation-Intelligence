from __future__ import annotations
import hashlib, json, os, re, unicodedata
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import (create_engine, MetaData, Table, Column, String, Text, Integer,
                        ForeignKey, UniqueConstraint, Index, select, insert, update, event)


def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def digest(value): return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
def key(kind, value): return kind + ':' + digest(value)[:32]
def legal_name(value):
    value = unicodedata.normalize('NFKC', value).casefold()
    value = re.sub(r'[^\w]+', ' ', value).strip()
    return re.sub(r'\b(?:limited|ltd|teoranta|dac|plc|uc)\s*$', '', value).strip()

m = MetaData()
entities = Table('entities', m, Column('id', String(80), primary_key=True), Column('kind', String(40), nullable=False), Column('label', Text, nullable=False), Column('native_id', String(200)), Column('name_key', Text, nullable=False), UniqueConstraint('kind', 'native_id'))
Index('ix_entities_name', entities.c.kind, entities.c.name_key)
sources = Table('sources', m, Column('id', String(40), primary_key=True), Column('publisher', Text, nullable=False), Column('url', Text, nullable=False), Column('approved_local', Integer, nullable=False, default=0), Column('origin_family', Text, nullable=False))
snapshots = Table('snapshots', m, Column('id', String(80), primary_key=True), Column('source_id', ForeignKey('sources.id'), nullable=False), Column('sha256', String(64), nullable=False), Column('retrieved_at', String(40), nullable=False), Column('record_count', Integer, nullable=False, default=0), UniqueConstraint('source_id','sha256'))
claims = Table('claims', m, Column('id', String(80), primary_key=True), Column('subject_id', ForeignKey('entities.id'), nullable=False), Column('predicate', String(80), nullable=False), Column('object_id', ForeignKey('entities.id')), Column('value_json', Text, nullable=False), Column('snapshot_id', ForeignKey('snapshots.id'), nullable=False), Column('locator', Text, nullable=False), Column('origin_family', Text, nullable=False), Column('observed_at', String(40), nullable=False), Column('valid_from', String(40)), Column('valid_to', String(40)), Column('status', String(24), nullable=False), Column('origin_status', String(24), nullable=False), Column('reviewed_at', String(40)), Column('supersedes_id', ForeignKey('claims.id')))
Index('ix_claim_subject', claims.c.subject_id, claims.c.predicate, claims.c.status)
suppressions = Table('suppressions', m, Column('entity_id', ForeignKey('entities.id'), primary_key=True), Column('reason', Text, nullable=False), Column('at', String(40), nullable=False))
runs = Table('runs', m, Column('id', String(80), primary_key=True), Column('source_id', ForeignKey('sources.id'), nullable=False), Column('snapshot_id', ForeignKey('snapshots.id'), nullable=False), Column('started_at', String(40), nullable=False), Column('finished_at', String(40), nullable=False), Column('result_json', Text, nullable=False))

class Store:
    def __init__(self, url=None, *, create_schema=True):
        url = url or os.environ.get('KW_DATABASE_URL','sqlite:///local/lead-intelligence.db')
        if url.startswith('postgres://'):url='postgresql+psycopg://'+url.removeprefix('postgres://')
        elif url.startswith('postgresql://'):url='postgresql+psycopg://'+url.removeprefix('postgresql://')
        if url.startswith('sqlite:///') and url != 'sqlite:///:memory:':
            Path(url.removeprefix('sqlite:///')).parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(url)
        if self.engine.dialect.name == 'sqlite':
            @event.listens_for(self.engine, 'connect')
            def fk(dbapi, _): dbapi.execute('PRAGMA foreign_keys=ON')
        if create_schema: m.create_all(self.engine)
    def put(self, c, table, row):
        # Portable deterministic inserts. Single writer for this release.
        pk = list(table.primary_key.columns)[0]
        if c.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert as upsert
            c.execute(upsert(table).values(**row).on_conflict_do_nothing(index_elements=[pk]))
        elif c.dialect.name == 'sqlite':
            from sqlalchemy.dialects.sqlite import insert as upsert
            c.execute(upsert(table).values(**row).on_conflict_do_nothing(index_elements=[pk]))
        else: raise RuntimeError('Unsupported database')
    def source(self,c,sid,publisher,url,approved_local=False,origin_family=None):
        self.put(c,sources,dict(id=sid,publisher=publisher,url=url,approved_local=int(approved_local),origin_family=origin_family or sid))
    def snapshot(self,c,sid,sha,count=0):
        source=c.execute(select(sources).where(sources.c.id==sid)).mappings().one()
        if not source['approved_local']: raise PermissionError('Source not approved for local import')
        ident=key('snapshot',[sid,sha]);self.put(c,snapshots,dict(id=ident,source_id=sid,sha256=sha,retrieved_at=now(),record_count=count));return ident
    def entity(self,c,kind,native_id,label):
        if not native_id: raise ValueError('Scoped identity required')
        ident=key(kind,native_id);self.put(c,entities,dict(id=ident,kind=kind,label=label,native_id=native_id,name_key=legal_name(label)));return ident
    def blocked(self,c,*ids):
        ids=[i for i in ids if i];return bool(ids and c.execute(select(suppressions.c.entity_id).where(suppressions.c.entity_id.in_(ids))).first())
    def claim(self,c,subject,predicate,value,snapshot,locator,*,object_id=None,status='pending',valid_from=None,valid_to=None,origin_family=None):
        if not locator.strip(): raise ValueError('Evidence locator required')
        if status not in {'pending','observed','inferred','accepted'}: raise ValueError('Invalid status')
        if self.blocked(c,subject,object_id): raise PermissionError('Suppressed entity')
        snap=c.execute(select(snapshots,sources.c.origin_family).join(sources,snapshots.c.source_id==sources.c.id).where(snapshots.c.id==snapshot)).mappings().one()
        family=origin_family or snap['origin_family']
        ident=key('claim',[subject,predicate,value,object_id,snapshot,locator,valid_from,valid_to])
        self.put(c,claims,dict(id=ident,subject_id=subject,predicate=predicate,object_id=object_id,value_json=json.dumps(value,ensure_ascii=False,sort_keys=True),snapshot_id=snapshot,locator=locator,origin_family=family,observed_at=snap['retrieved_at'],valid_from=valid_from,valid_to=valid_to,status=status,origin_status=status,reviewed_at=now() if status=='accepted' else None,supersedes_id=None));return ident
    def review(self,c,claim_id,decision):
        if decision not in {'accepted','rejected','retracted'}: raise ValueError('Invalid review decision')
        row=c.execute(select(claims).where(claims.c.id==claim_id)).mappings().one()
        if self.blocked(c,row['subject_id'],row['object_id']):raise PermissionError('Suppressed entity')
        if row['origin_status']=='inferred' and decision=='accepted':raise ValueError('Inference cannot be promoted without new observed evidence')
        if row['status']=='retracted' and decision=='accepted':raise ValueError('Retracted claim cannot be restored')
        c.execute(update(claims).where(claims.c.id==claim_id).values(status=decision,reviewed_at=now()))
    def suppress(self,c,entity_id,reason): self.put(c,suppressions,dict(entity_id=entity_id,reason=reason,at=now()))
    def resolve(self,c,name):
        return [dict(r) for r in c.execute(select(entities).where(entities.c.kind=='legal_entity',entities.c.name_key==legal_name(name))).mappings() if not self.blocked(c,r['id'])]
