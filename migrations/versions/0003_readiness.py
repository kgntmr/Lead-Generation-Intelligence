"""Persistent company-only vector projection and verifier request ledger."""
from alembic import op
from sqlalchemy import text
revision='0003_readiness'
down_revision='0002_operations'
branch_labels=None
depends_on=None

def upgrade():
    c=op.get_bind()
    c.exec_driver_sql("""CREATE TABLE verification_requests (
        id VARCHAR(80) PRIMARY KEY,
        candidate_claim VARCHAR(80) NOT NULL REFERENCES claims(id),
        provider VARCHAR(80) NOT NULL,
        policy_version VARCHAR(80) NOT NULL,
        state VARCHAR(24) NOT NULL,
        reserved_cents INTEGER NOT NULL CHECK (reserved_cents >= 0),
        requested_at VARCHAR(40) NOT NULL,
        result_json TEXT
    )""")
    if c.dialect.name=='postgresql':
        c.exec_driver_sql('CREATE EXTENSION IF NOT EXISTS vector')
        c.exec_driver_sql("""CREATE TABLE company_search_documents (
            entity_id VARCHAR(80) REFERENCES entities(id) ON DELETE CASCADE,
            model_id VARCHAR(160) NOT NULL,
            body TEXT NOT NULL, content_hash VARCHAR(64) NOT NULL,
            claim_ids TEXT NOT NULL, expires_at TIMESTAMPTZ,
            embedding vector(384) NOT NULL,
            tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple',body)) STORED,
            PRIMARY KEY(entity_id, model_id)
        )""")
        c.exec_driver_sql("CREATE INDEX kw_company_tsv_idx ON company_search_documents USING gin(tsv)")
        c.exec_driver_sql("CREATE INDEX kw_company_hnsw_idx ON company_search_documents USING hnsw(embedding vector_cosine_ops)")
        # All input mutations remove derived documents in the same transaction.
        c.exec_driver_sql("""CREATE FUNCTION kw_invalidate_company() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        DECLARE old_id varchar(80); new_id varchar(80);
        BEGIN
          IF TG_TABLE_NAME='claims' THEN
            IF TG_OP <> 'INSERT' THEN old_id=OLD.subject_id; END IF;
            IF TG_OP <> 'DELETE' THEN new_id=NEW.subject_id; END IF;
          ELSIF TG_TABLE_NAME='entities' THEN
            IF TG_OP <> 'INSERT' THEN old_id=OLD.id; END IF;
            IF TG_OP <> 'DELETE' THEN new_id=NEW.id; END IF;
          ELSE
            IF TG_OP <> 'INSERT' THEN old_id=OLD.entity_id; END IF;
            IF TG_OP <> 'DELETE' THEN new_id=NEW.entity_id; END IF;
          END IF;
          PERFORM id FROM public.entities WHERE id IN (old_id,new_id) ORDER BY id FOR UPDATE;
          DELETE FROM public.company_search_documents WHERE entity_id IN (old_id,new_id);
          RETURN NULL;
        END $$""")
        c.exec_driver_sql("""CREATE FUNCTION kw_lock_suppression() RETURNS trigger
          LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
          BEGIN
            PERFORM pg_advisory_xact_lock(726104018);
            RETURN NEW;
          END $$""")
        c.exec_driver_sql("CREATE TRIGGER kw_lock_suppressions BEFORE INSERT OR UPDATE ON suppressions FOR EACH ROW EXECUTE FUNCTION kw_lock_suppression()")
        # Insert of a previously unseen entity cannot invalidate a projection.
        c.exec_driver_sql("CREATE TRIGGER kw_invalidate_entities AFTER UPDATE OR DELETE ON entities FOR EACH ROW EXECUTE FUNCTION kw_invalidate_company()")
        c.exec_driver_sql("CREATE TRIGGER kw_invalidate_claims AFTER INSERT OR UPDATE OR DELETE ON claims FOR EACH ROW EXECUTE FUNCTION kw_invalidate_company()")
        c.exec_driver_sql("CREATE TRIGGER kw_invalidate_suppressions AFTER INSERT OR UPDATE OR DELETE ON suppressions FOR EACH ROW EXECUTE FUNCTION kw_invalidate_company()")

def downgrade():raise RuntimeError('Restore verified backup instead of destructive downgrade')
