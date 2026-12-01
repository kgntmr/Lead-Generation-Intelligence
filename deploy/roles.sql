-- Run as the migration administrator, never as the runtime service.
-- LOGIN principals and their passwords are provisioned privately by the operator.
DO $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_api') THEN CREATE ROLE kw_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_worker') THEN CREATE ROLE kw_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; END IF;
END $$;
ALTER ROLE kw_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE kw_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO kw_api,kw_worker;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM kw_api,kw_worker;
GRANT SELECT ON entities,claims,company_search_documents,alembic_version TO kw_api;
GRANT SELECT(entity_id) ON suppressions TO kw_api;
GRANT INSERT(entity_id,reason,at) ON suppressions TO kw_api;
GRANT UPDATE(status,reviewed_at) ON claims TO kw_api;
GRANT INSERT ON audit_events TO kw_api;
GRANT SELECT(id,source_id,enabled,expires_at,last_success,next_due) ON source_policies TO kw_api;
GRANT SELECT(id,state,attempts,error_code,created_at) ON research_jobs TO kw_api;
GRANT SELECT,INSERT ON entities,sources,snapshots,claims,runs TO kw_worker;
GRANT UPDATE(record_count) ON snapshots TO kw_worker;
GRANT SELECT,INSERT,UPDATE ON source_policies,research_jobs,fetch_reservations,daily_quotas TO kw_worker;
GRANT SELECT(entity_id) ON suppressions TO kw_worker;
GRANT SELECT,INSERT,UPDATE,DELETE ON company_search_documents TO kw_worker;
-- The worker acquires a row lock when refreshing a projection; do not grant
-- UPDATE on canonical identity fields or grant personal data access.
GRANT UPDATE(name_key) ON entities TO kw_worker;
ALTER TABLE entities ENABLE ROW LEVEL SECURITY;
ALTER TABLE claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE company_search_documents ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_api_entity ON entities;
CREATE POLICY kw_api_entity ON entities FOR SELECT TO kw_api
 USING (kind IN ('legal_entity','trading_business','buying_account','discovery_candidate'));
DROP POLICY IF EXISTS kw_worker_entity ON entities;
CREATE POLICY kw_worker_entity ON entities FOR ALL TO kw_worker
 USING (kind IN ('legal_entity','trading_business','buying_account','discovery_candidate','source_observation','filing'))
 WITH CHECK (kind IN ('legal_entity','trading_business','buying_account','discovery_candidate','source_observation','filing'));
DROP POLICY IF EXISTS kw_api_claim ON claims;
CREATE POLICY kw_api_claim ON claims FOR SELECT TO kw_api USING (
 predicate IN ('registry_observation','qualification_evidence','description','event_title','company_name','legal_id','resource_url','technology','business_event','business_channel','supplies','distributes_for','part_of','operates_as','represents_buying_account')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND (object_id IS NULL OR EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id))
);
DROP POLICY IF EXISTS kw_api_review ON claims;
CREATE POLICY kw_api_review ON claims FOR UPDATE TO kw_api USING (
 predicate IN ('registry_observation','qualification_evidence','description','event_title','company_name','legal_id','resource_url','technology','business_event','business_channel','supplies','distributes_for','part_of','operates_as','represents_buying_account')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND (object_id IS NULL OR EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id))
) WITH CHECK (
 status IN ('accepted','rejected','retracted')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND (object_id IS NULL OR EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id))
);
DROP POLICY IF EXISTS kw_worker_claim ON claims;
CREATE POLICY kw_worker_claim ON claims FOR ALL TO kw_worker USING (
 predicate IN ('registry_observation','qualification_evidence','description','event_title','company_name','legal_id','resource_url','technology','business_event','business_channel','has_filing','supplies','distributes_for','part_of','operates_as','represents_buying_account')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND (object_id IS NULL OR EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id))
) WITH CHECK (
 status IN ('observed','pending')
 AND predicate IN ('registry_observation','description','event_title','company_name','legal_id','resource_url','technology','business_event','business_channel','has_filing','supplies','distributes_for','part_of','operates_as','represents_buying_account')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND (object_id IS NULL OR EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id))
);
DROP POLICY IF EXISTS kw_api_index ON company_search_documents;
CREATE POLICY kw_api_index ON company_search_documents FOR SELECT TO kw_api USING (
 EXISTS(SELECT 1 FROM entities e WHERE e.id=entity_id)
 AND NOT EXISTS(SELECT 1 FROM suppressions s WHERE s.entity_id=company_search_documents.entity_id));
DROP POLICY IF EXISTS kw_worker_index ON company_search_documents;
CREATE POLICY kw_worker_index ON company_search_documents FOR ALL TO kw_worker
 USING (EXISTS(SELECT 1 FROM entities e WHERE e.id=entity_id))
 WITH CHECK (EXISTS(SELECT 1 FROM entities e WHERE e.id=entity_id AND e.kind IN ('legal_entity','trading_business','buying_account')) AND NOT EXISTS(SELECT 1 FROM suppressions s WHERE s.entity_id=company_search_documents.entity_id));
-- No verifier tables, named contact columns, source payload store or migration
-- authority granted to either runtime group. Separate backup/restore operator.

-- Job records contain only request parameters and company IDs. API enforces actor ownership.
GRANT SELECT,INSERT,UPDATE ON lead_requests TO kw_api;
GRANT SELECT,INSERT,UPDATE,DELETE ON lead_request_results TO kw_api;
