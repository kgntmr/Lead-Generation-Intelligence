"""Private authoritative research graph snapshot and immutable archive receipts.

Only the dedicated import role can write; owner API reads current indexed rows.
Archive bytes (including journal/sources/snapshots) are never exposed by the API.
"""
from sqlalchemy import Table, Column, String, Text, Integer, LargeBinary, Index, Boolean, ForeignKey, BigInteger
from .store import m

versions=Table('market_research_versions',m,
    Column('version',Integer,primary_key=True),Column('digest',String(64),nullable=False,unique=True),
    Column('counts_json',Text,nullable=False),Column('imported_at',String(40),nullable=False))
archives=Table('market_research_archives',m,
    Column('version',Integer,ForeignKey(versions.c.version),primary_key=True),Column('archive',LargeBinary,nullable=False))
nodes=Table('market_research_nodes',m,
    Column('id',String(80),primary_key=True),Column('version',Integer,ForeignKey(versions.c.version),nullable=False),
    Column('kind',String(40),nullable=False),Column('label',Text,nullable=False),Column('title',Text,nullable=False),
    Column('payload_json',Text,nullable=False),
    Column('industry_tags',Text,nullable=False,server_default='|'),
    Column('industry',String(120),nullable=False,server_default=''),
    Column('employees_low',Integer),Column('employees_high',Integer),
    Column('revenue_low',BigInteger),Column('revenue_high',BigInteger),
    Column('classification_json',Text,nullable=False,server_default='{}'))
claims=Table('market_research_claims',m,
    Column('id',String(80),primary_key=True),Column('version',Integer,ForeignKey(versions.c.version),nullable=False),
    Column('subject_id',String(80),nullable=False),Column('object_id',String(80)),Column('predicate',String(80),nullable=False),
    Column('status',String(24),nullable=False),Column('basis',String(32),nullable=False),Column('relation_kind',String(80)),
    Column('directed',Boolean,nullable=False),Column('source_host',Text,nullable=False),Column('checked',String(40)),
    Column('period',Text),Column('payload_json',Text,nullable=False))
Index('ix_market_research_node_version',nodes.c.version,nodes.c.kind,nodes.c.id)
Index('ix_market_research_claim_subject',claims.c.version,claims.c.subject_id)
Index('ix_market_research_claim_object',claims.c.version,claims.c.object_id)
TABLES=(versions,archives,nodes,claims)
READ_TABLES=(versions,nodes,claims)

def owner_statements():
    for t in READ_TABLES:
        name=t.name
        yield f'REVOKE ALL ON public.{name} FROM PUBLIC,kw_sales_api'
        yield f'GRANT SELECT ON public.{name} TO kw_sales_api'
        yield f'DROP POLICY IF EXISTS kw_market_owner ON public.{name}'
        yield f"CREATE POLICY kw_market_owner ON public.{name} FOR SELECT TO kw_sales_api USING (current_setting('kw.sales_owner',true)='1')"
    yield 'REVOKE ALL ON public.market_research_archives FROM PUBLIC,kw_sales_api'

def importer_statements():
    for t in TABLES:
        name=t.name
        yield f'REVOKE ALL ON public.{name} FROM kw_sales_import'
        privileges='INSERT' if t is archives else 'SELECT,INSERT' if t is versions else 'SELECT,INSERT,UPDATE'
        yield f'GRANT {privileges} ON public.{name} TO kw_sales_import'
        yield f'DROP POLICY IF EXISTS kw_market_import ON public.{name}'
        yield f'CREATE POLICY kw_market_import ON public.{name} FOR ALL TO kw_sales_import USING (true) WITH CHECK (true)'
