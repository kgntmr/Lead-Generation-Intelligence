"""Document-level research provenance, not a second store of contact values."""
import json,re
from datetime import timedelta
from sqlalchemy import Table,Column,String,Text,Integer,DateTime,ForeignKey,select,delete
from .store import m,key
from .production_store import utcnow,aware,insert_once
from .discovery_scope import split_locator

documents=Table('professional_document_evidence',m,
    Column('id',String(80),primary_key=True),
    Column('request_id',ForeignKey('lead_requests.id'),nullable=False,index=True),
    Column('job_id',ForeignKey('research_jobs.id'),nullable=False),
    Column('company_id',ForeignKey('entities.id'),nullable=False,index=True),
    Column('snapshot_id',ForeignKey('snapshots.id'),nullable=False,index=True),
    Column('document_url',Text,nullable=False),
    Column('source_category',String(40),nullable=False),
    Column('publication_on',String(10)),
    Column('content_sha256',String(64),nullable=False),
    Column('extraction_method',String(40),nullable=False),
    Column('mode',String(24),nullable=False),
    Column('role_terms',Text),
    Column('observations',Integer,nullable=False),
    Column('retrieved_at',DateTime(timezone=True),nullable=False),
    Column('expires_at',DateTime(timezone=True),nullable=False))

# Page metadata, not a contact claim. Keep it under the receipt's existing
# expiry, request ownership and suppression controls.
PROTECTED_HTML = 'html_jsonld_visible_email_protected'


def protected_email_seen(c, company_id, request_id):
    return c.execute(select(documents.c.id).where(
        documents.c.company_id == company_id,
        documents.c.request_id == request_id,
        documents.c.source_category == 'first_party',
        documents.c.extraction_method == PROTECTED_HTML,
        documents.c.expires_at > utcnow(),
    ).limit(1)).first() is not None


def record(c,job,company_id,snapshot_id,url,sha,category,published,method,mode,count,*,raw_html=None):
    from .contact_queue import tasks
    from .role_index import encode
    request_id=c.execute(select(tasks.c.request_id).where(tasks.c.job_id==job['id'])).scalar_one()
    stamp=utcnow()
    ident=key('document_evidence',[job['id'],snapshot_id,url])
    insert_once(c,documents,{'id':ident,'request_id':request_id,'job_id':job['id'],'company_id':company_id,
        'snapshot_id':snapshot_id,'document_url':url,'source_category':category,'publication_on':published,
        'content_sha256':sha,'extraction_method':method,'mode':mode,'observations':count,
        'role_terms':encode(raw_html) if raw_html else None,
        'retrieved_at':stamp,'expires_at':stamp+timedelta(days=90)})
    return ident

def provenance(c,claim):
    url,loc=split_locator(claim['locator'])
    if not url:return []
    q=select(documents).where(documents.c.snapshot_id==claim['snapshot_id'],documents.c.document_url==url,documents.c.company_id==(claim['object_id'] or claim['subject_id']),documents.c.expires_at>utcnow()).order_by(documents.c.retrieved_at.desc()).limit(5)
    return [{'document_evidence_id':r['id'],'research_run_id':r['request_id'],'job_id':r['job_id'],
        'source_category':r['source_category'],'extraction_method':r['extraction_method'],
        'document_sha256':r['content_sha256'],'publication_on':r['publication_on'],
        'retrieved_at':aware(r['retrieved_at']).isoformat(),'mode':r['mode']} for r in c.execute(q).mappings()]

def prune(c):
    return c.execute(delete(documents).where(documents.c.expires_at<=utcnow())).rowcount
