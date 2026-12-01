"""PostgreSQL FTS + versioned 384-dimension company-only vector retrieval."""
import hashlib, json, math
from datetime import datetime, timezone
from sqlalchemy import select, text
from .store import entities, claims, suppressions
from .intelligence import current
from .semantic import model_digest

COMPANY_KINDS=('legal_entity','trading_business','buying_account')

def vector_literal(vector):
    values=[float(v) for v in vector]
    if len(values)!=384 or not all(math.isfinite(v) for v in values) or not any(values):
        raise ValueError('Nonzero finite 384-dimension vector required')
    return '['+','.join(format(v,'.9g') for v in values)+']'

def refresh_document(c, ident, model_id, encode):
    if c.dialect.name!='postgresql':raise RuntimeError('pgvector requires PostgreSQL')
    if not model_id or len(model_id)>160:raise ValueError('Model ID required')
    entity=c.execute(select(entities).where(entities.c.id==ident,entities.c.kind.in_(COMPANY_KINDS)).with_for_update()).mappings().first()
    if not entity or c.execute(select(suppressions.c.entity_id).where(suppressions.c.entity_id==ident)).first():
        c.execute(text('DELETE FROM company_search_documents WHERE entity_id=:id'),{'id':ident})
        return False
    # Include reviewed company descriptions only; never people or arbitrary source excerpts.
    rows=list(c.execute(select(claims).where(claims.c.subject_id==ident,claims.c.object_id.is_(None),claims.c.predicate=='description',claims.c.status=='accepted').order_by(claims.c.id)).mappings())
    active=[r for r in rows if current(r)]
    body=entity['label'][:300]; ids=[]; expiry=[]
    for r in active[:10]:
        value=json.loads(r['value_json'])
        if isinstance(value,str):
            body+=' '+value[:2000]; ids.append(r['id'])
            if r['valid_to']:expiry.append(datetime.fromisoformat(r['valid_to']))
    # Avoid accidental data leakage from reviewed text containing direct email addresses.
    if '@' in body:raise ValueError('Personal contact-like data not permitted in company projection')
    digest=hashlib.sha256(body.encode()).hexdigest()
    prev=c.execute(text('SELECT content_hash FROM company_search_documents WHERE entity_id=:id AND model_id=:model'),{'id':ident,'model':model_id}).scalar_one_or_none()
    if prev==digest:return False
    v=vector_literal(encode([body])[0])
    c.execute(text("""INSERT INTO company_search_documents(entity_id,model_id,body,content_hash,claim_ids,expires_at,embedding)
        VALUES(:id,:model,:body,:hash,:claims,:expiry,CAST(:vector AS vector))
        ON CONFLICT(entity_id,model_id) DO UPDATE SET body=EXCLUDED.body,content_hash=EXCLUDED.content_hash,claim_ids=EXCLUDED.claim_ids,expires_at=EXCLUDED.expires_at,embedding=EXCLUDED.embedding"""),
        dict(id=ident,model=model_id,body=body,hash=digest,claims=json.dumps(ids),expiry=min(expiry) if expiry else None,vector=v))
    return True

def rank_hybrid(c, query, embedding, model_id, limit=20, *, exact=True):
    if c.dialect.name!='postgresql':raise RuntimeError('pgvector requires PostgreSQL')
    if not 1<=limit<=50 or not 1<=len(query)<=200:raise ValueError('Invalid search limits')
    if exact:
        # Force exact baseline for correctness/quality evaluation. Scoped to transaction.
        c.execute(text('SET LOCAL enable_indexscan = off'))
        c.execute(text('SET LOCAL enable_bitmapscan = off'))
        c.execute(text('SET LOCAL enable_indexonlyscan = off'))
    else:
        c.execute(text("SET LOCAL hnsw.iterative_scan = 'strict_order'"))
    params={'q':query,'v':vector_literal(embedding),'model':model_id,'cap':min(limit*5,250),'limit':limit}
    sql="""WITH lexical AS (
        SELECT d.entity_id, ts_rank_cd(d.tsv,websearch_to_tsquery('simple',:q)) AS score
        FROM company_search_documents d JOIN entities e ON e.id=d.entity_id
        WHERE d.model_id=:model AND (d.expires_at IS NULL OR d.expires_at>now())
          AND e.kind IN ('legal_entity','trading_business','buying_account')
          AND NOT EXISTS (SELECT 1 FROM suppressions s WHERE s.entity_id=d.entity_id)
          AND d.tsv @@ websearch_to_tsquery('simple',:q)
        ORDER BY score DESC,d.entity_id LIMIT :cap
    ), vectors AS (
        SELECT d.entity_id,d.embedding <=> CAST(:v AS vector) AS distance
        FROM company_search_documents d JOIN entities e ON e.id=d.entity_id
        WHERE d.model_id=:model AND (d.expires_at IS NULL OR d.expires_at>now())
          AND e.kind IN ('legal_entity','trading_business','buying_account')
          AND NOT EXISTS (SELECT 1 FROM suppressions s WHERE s.entity_id=d.entity_id)
        ORDER BY d.embedding <=> CAST(:v AS vector) LIMIT :cap
    ), ranks AS (
        SELECT entity_id,1.0/(60+row_number() OVER(ORDER BY score DESC,entity_id)) AS score FROM lexical
        UNION ALL
        SELECT entity_id,1.0/(60+row_number() OVER(ORDER BY distance,entity_id)) FROM vectors
    )
    SELECT e.id,e.label AS company,SUM(r.score) AS score
    FROM ranks r JOIN entities e ON e.id=r.entity_id
    GROUP BY e.id,e.label ORDER BY score DESC,e.id LIMIT :limit"""
    return [{**dict(r),'score':float(r['score']),'semantic_used':True,'qualification':'requires_independent_review'} for r in c.execute(text(sql),params).mappings()]

def load_encoder(path, expected_sha256):
    if model_digest(path)!=expected_sha256:raise ValueError('Unapproved model checksum')
    from sentence_transformers import SentenceTransformer
    model=SentenceTransformer(str(path),local_files_only=True,trust_remote_code=False,device='cpu')
    if model.get_sentence_embedding_dimension()!=384:raise ValueError('Model dimension mismatch')
    return lambda values:model.encode(values,normalize_embeddings=True,batch_size=32,show_progress_bar=False)
