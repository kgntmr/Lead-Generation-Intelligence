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
-- lead_status corpus state: import count and last import time only.
GRANT SELECT(finished_at) ON runs TO kw_api;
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

-- Separate owner-approved contact projection; do not broaden kw_api.
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_contact_reader') THEN CREATE ROLE kw_contact_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; END IF;
END $$;
ALTER ROLE kw_contact_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT USAGE ON SCHEMA public TO kw_contact_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM kw_contact_reader;
GRANT SELECT ON entities,claims,sources,snapshots TO kw_contact_reader;
GRANT SELECT(entity_id) ON suppressions TO kw_contact_reader;
DROP POLICY IF EXISTS kw_contact_entities ON entities;
CREATE POLICY kw_contact_entities ON entities FOR SELECT TO kw_contact_reader USING (
 kind IN ('legal_entity','trading_business','buying_account','person')
 AND NOT EXISTS(SELECT 1 FROM suppressions s WHERE s.entity_id=entities.id));
DROP POLICY IF EXISTS kw_contact_claims ON claims;
CREATE POLICY kw_contact_claims ON claims FOR SELECT TO kw_contact_reader USING (
 (status='accepted' OR (predicate='works_at' AND status='retracted' AND valid_to IS NOT NULL)) AND origin_status<>'inferred'
 AND predicate IN ('works_at','professional_profile','professional_email_candidate','professional_phone','professional_departure','professional_role_change','registry_observation','qualification_evidence','mail_domain','website_domain','description','company_profile','company_type','business_address','company_industry','business_channel','company_identity_observation','company_redirect_candidate')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND (object_id IS NULL OR EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id)));

-- Separate credentials for collection, review, and independent verification.
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_contact_worker') THEN CREATE ROLE kw_contact_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_contact_reviewer') THEN CREATE ROLE kw_contact_reviewer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_contact_verifier') THEN CREATE ROLE kw_contact_verifier NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS; END IF;
END $$;
ALTER ROLE kw_contact_worker NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE kw_contact_reviewer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER ROLE kw_contact_verifier NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT USAGE ON SCHEMA public TO kw_contact_worker,kw_contact_reviewer,kw_contact_verifier;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM kw_contact_worker,kw_contact_reviewer,kw_contact_verifier;
GRANT SELECT ON entities,claims,sources,snapshots,source_policies,professional_source_bindings TO kw_contact_worker,kw_contact_reviewer,kw_contact_verifier;
GRANT SELECT(entity_id) ON suppressions TO kw_contact_worker,kw_contact_reviewer,kw_contact_verifier;
GRANT SELECT ON source_policies,professional_source_bindings,verification_results TO kw_contact_reader;
GRANT SELECT,INSERT ON professional_wakes TO kw_api;
GRANT SELECT ON professional_request_jobs TO kw_api;
GRANT SELECT(result) ON research_jobs TO kw_api;
GRANT SELECT ON lead_requests,lead_request_results TO kw_contact_worker;
GRANT SELECT,UPDATE ON professional_wakes TO kw_contact_worker;
GRANT SELECT,INSERT ON professional_request_jobs TO kw_contact_worker;
GRANT SELECT,INSERT,UPDATE ON professional_host_quotas,daily_quotas,fetch_reservations,research_jobs TO kw_contact_worker;
GRANT INSERT ON entities,claims,snapshots TO kw_contact_worker;
GRANT INSERT ON claims,audit_events TO kw_contact_reviewer;
GRANT UPDATE(status,reviewed_at,supersedes_id,valid_to) ON claims TO kw_contact_reviewer;
GRANT SELECT,INSERT,UPDATE ON verification_requests TO kw_contact_verifier;
GRANT SELECT,INSERT ON verification_results TO kw_contact_verifier;
ALTER TABLE source_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE research_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE verification_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE verification_requests ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_policy_api ON source_policies;
CREATE POLICY kw_policy_api ON source_policies FOR SELECT TO kw_api USING (true);
DROP POLICY IF EXISTS kw_policy_company ON source_policies;
CREATE POLICY kw_policy_company ON source_policies FOR ALL TO kw_worker USING (adapter<>'professional_page') WITH CHECK (adapter<>'professional_page');
DROP POLICY IF EXISTS kw_policy_contact ON source_policies;
CREATE POLICY kw_policy_contact ON source_policies FOR SELECT TO kw_contact_worker,kw_contact_reader,kw_contact_reviewer,kw_contact_verifier USING (adapter='professional_page');
DROP POLICY IF EXISTS kw_jobs_api ON research_jobs;
CREATE POLICY kw_jobs_api ON research_jobs FOR SELECT TO kw_api USING (true);
DROP POLICY IF EXISTS kw_jobs_company ON research_jobs;
CREATE POLICY kw_jobs_company ON research_jobs FOR ALL TO kw_worker
 USING (EXISTS(SELECT 1 FROM source_policies p WHERE p.id=policy_id AND p.adapter<>'professional_page'))
 WITH CHECK (EXISTS(SELECT 1 FROM source_policies p WHERE p.id=policy_id AND p.adapter<>'professional_page'));
DROP POLICY IF EXISTS kw_jobs_contact ON research_jobs;
CREATE POLICY kw_jobs_contact ON research_jobs FOR ALL TO kw_contact_worker
 USING (EXISTS(SELECT 1 FROM source_policies p WHERE p.id=policy_id AND p.adapter='professional_page'))
 WITH CHECK (EXISTS(SELECT 1 FROM source_policies p WHERE p.id=policy_id AND p.adapter='professional_page'));
DROP POLICY IF EXISTS kw_contact_operator_entities ON entities;
CREATE POLICY kw_contact_operator_entities ON entities FOR SELECT TO kw_contact_worker,kw_contact_reviewer,kw_contact_verifier
 USING (kind IN ('legal_entity','trading_business','buying_account','person') AND NOT EXISTS(SELECT 1 FROM suppressions s WHERE s.entity_id=entities.id));
DROP POLICY IF EXISTS kw_contact_worker_insert_entity ON entities;
CREATE POLICY kw_contact_worker_insert_entity ON entities FOR INSERT TO kw_contact_worker
 WITH CHECK (kind='person' AND NOT EXISTS(SELECT 1 FROM suppressions s WHERE s.entity_id=entities.id));
DROP POLICY IF EXISTS kw_contact_operator_claims ON claims;
CREATE POLICY kw_contact_operator_claims ON claims FOR SELECT TO kw_contact_worker,kw_contact_reviewer,kw_contact_verifier USING (
 predicate IN ('works_at','professional_profile','professional_email_candidate','professional_phone','professional_departure','registry_observation','qualification_evidence','mail_domain','website_domain','description','company_profile','company_type','business_address','company_industry','business_channel','company_identity_observation','company_redirect_candidate')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND (object_id IS NULL OR EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id)));
DROP POLICY IF EXISTS kw_contact_worker_insert_claim ON claims;
CREATE POLICY kw_contact_worker_insert_claim ON claims FOR INSERT TO kw_contact_worker WITH CHECK (
 status='pending' AND origin_status='pending'
 AND predicate IN ('works_at','professional_profile','professional_email_candidate','professional_phone')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id AND e.kind='person')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id AND e.kind='legal_entity'));
DROP POLICY IF EXISTS kw_contact_reviewer_role_changes ON claims;
CREATE POLICY kw_contact_reviewer_role_changes ON claims FOR SELECT TO kw_contact_reviewer USING (
 predicate='professional_role_change' AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id)
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id));
DROP POLICY IF EXISTS kw_contact_reviewer_insert_claim ON claims;
CREATE POLICY kw_contact_reviewer_insert_claim ON claims FOR INSERT TO kw_contact_reviewer WITH CHECK (
 status='accepted' AND origin_status<>'inferred'
 AND predicate IN ('works_at','professional_profile','professional_email_candidate','professional_phone','professional_departure','professional_role_change')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id AND e.kind='person')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id AND e.kind='legal_entity'));
DROP POLICY IF EXISTS kw_contact_reviewer_update_claim ON claims;
CREATE POLICY kw_contact_reviewer_update_claim ON claims FOR UPDATE TO kw_contact_reviewer USING (
 predicate IN ('works_at','professional_profile','professional_email_candidate','professional_phone','professional_departure')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id AND e.kind='person')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id AND e.kind='legal_entity'))
 WITH CHECK (status IN ('accepted','rejected','retracted') AND (origin_status<>'inferred' OR status<>'accepted')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id AND e.kind='person')
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=object_id AND e.kind='legal_entity'));
DROP POLICY IF EXISTS kw_contact_verify_read ON verification_results;
CREATE POLICY kw_contact_verify_read ON verification_results FOR SELECT TO kw_contact_reader,kw_contact_verifier
 USING (EXISTS(SELECT 1 FROM claims c WHERE c.id=candidate_claim AND c.status='accepted' AND c.predicate='professional_email_candidate'));
DROP POLICY IF EXISTS kw_contact_verify_write ON verification_results;
CREATE POLICY kw_contact_verify_write ON verification_results FOR INSERT TO kw_contact_verifier
 WITH CHECK (EXISTS(SELECT 1 FROM claims c WHERE c.id=candidate_claim AND c.status='accepted' AND c.predicate='professional_email_candidate'));
DROP POLICY IF EXISTS kw_contact_verify_ledger ON verification_requests;
CREATE POLICY kw_contact_verify_ledger ON verification_requests FOR ALL TO kw_contact_verifier
 USING (EXISTS(SELECT 1 FROM claims c WHERE c.id=candidate_claim AND c.status='accepted' AND c.predicate='professional_email_candidate'))
 WITH CHECK (EXISTS(SELECT 1 FROM claims c WHERE c.id=candidate_claim AND c.status='accepted' AND c.predicate='professional_email_candidate'));

GRANT SELECT,INSERT,UPDATE,DELETE ON professional_watchlists TO kw_api;

DROP POLICY IF EXISTS kw_company_contact_worker_insert ON claims;
CREATE POLICY kw_company_contact_worker_insert ON claims FOR INSERT TO kw_contact_worker WITH CHECK (
 status='pending' AND origin_status='pending' AND predicate IN ('business_channel','company_profile','mail_domain','company_identity_observation','company_redirect_candidate')
 AND object_id IS NULL AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id AND e.kind='legal_entity'));
DROP POLICY IF EXISTS kw_company_contact_reviewer_update ON claims;
CREATE POLICY kw_company_contact_reviewer_update ON claims FOR UPDATE TO kw_contact_reviewer USING (
 predicate IN ('business_channel','company_profile','mail_domain','company_identity_observation','company_redirect_candidate') AND object_id IS NULL
 AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id AND e.kind='legal_entity'))
 WITH CHECK (status IN ('accepted','rejected','retracted') AND (origin_status<>'inferred' OR status<>'accepted')
 AND object_id IS NULL AND EXISTS(SELECT 1 FROM entities e WHERE e.id=subject_id AND e.kind='legal_entity'));

-- Runtime roles may read reviewed scope records but cannot widen them.
GRANT SELECT ON professional_discovery_scopes TO kw_contact_worker,kw_contact_reader,kw_contact_reviewer,kw_contact_verifier;

-- New-publisher search locators are private; the company API sees counts only.
GRANT SELECT ON publisher_search_runs TO kw_api;
GRANT SELECT,INSERT,UPDATE ON publisher_search_runs,publisher_search_quotas TO kw_contact_worker;
GRANT SELECT,INSERT ON publisher_candidates TO kw_contact_worker;
GRANT SELECT ON publisher_search_runs,publisher_candidates TO kw_contact_reader;

-- Derived research receipts never contain inferred addresses. Separate owner reader.
GRANT SELECT,INSERT,DELETE ON company_email_pattern_receipts,email_enrichment_receipts TO kw_contact_worker;
GRANT SELECT,INSERT,UPDATE,DELETE ON email_domain_validation TO kw_contact_worker;
GRANT SELECT ON email_domain_validation TO kw_contact_reader;
GRANT SELECT ON email_enrichment_receipts TO kw_api;
ALTER TABLE company_email_pattern_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE email_enrichment_receipts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_pattern_worker ON company_email_pattern_receipts;
CREATE POLICY kw_pattern_worker ON company_email_pattern_receipts FOR ALL TO kw_contact_worker
 USING (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id))
 WITH CHECK (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id AND e.kind='legal_entity'));
DROP POLICY IF EXISTS kw_enrichment_worker ON email_enrichment_receipts;
CREATE POLICY kw_enrichment_worker ON email_enrichment_receipts FOR ALL TO kw_contact_worker
 USING (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id))
 WITH CHECK (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id AND e.kind='legal_entity'));
DROP POLICY IF EXISTS kw_enrichment_api ON email_enrichment_receipts;
CREATE POLICY kw_enrichment_api ON email_enrichment_receipts FOR SELECT TO kw_api
 USING (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id));

-- Reverse proposals contain no raw query. Worker and private reader alone
-- can resolve the source association; general API gets aggregate counts.
GRANT SELECT,INSERT ON publisher_reverse_bindings TO kw_contact_worker;
GRANT SELECT ON publisher_reverse_bindings TO kw_contact_reader;
GRANT SELECT(search_id) ON publisher_reverse_bindings TO kw_api;

-- Scoped document receipts contain locators and hashes, not raw contacts.
GRANT SELECT,INSERT,DELETE ON professional_document_evidence TO kw_contact_worker;
GRANT SELECT ON professional_document_evidence TO kw_contact_reader,kw_contact_reviewer,kw_contact_verifier;
ALTER TABLE professional_document_evidence ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_document_evidence_worker ON professional_document_evidence;
CREATE POLICY kw_document_evidence_worker ON professional_document_evidence FOR ALL TO kw_contact_worker
 USING (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id))
 WITH CHECK (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id AND e.kind='legal_entity'));
DROP POLICY IF EXISTS kw_document_evidence_review ON professional_document_evidence;
CREATE POLICY kw_document_evidence_review ON professional_document_evidence FOR SELECT TO kw_contact_reader,kw_contact_reviewer,kw_contact_verifier
 USING (EXISTS(SELECT 1 FROM entities e WHERE e.id=company_id));

-- Narrow operational receipts; no raw contact data.
GRANT SELECT,INSERT,DELETE ON worker_command_receipts TO kw_contact_worker;
GRANT SELECT,INSERT,UPDATE,DELETE ON research_stage_failures TO kw_contact_worker;
GRANT SELECT ON research_stage_failures TO kw_api;
GRANT EXECUTE ON FUNCTION public.kw_company_channel_allowed(text) TO kw_api,kw_contact_reader,kw_contact_worker,kw_contact_reviewer,kw_contact_verifier;

-- No API or general worker access to unreviewed identities or predicted addresses.
GRANT SELECT(request_id,company_id,state,dispatched,live,started_at,expires_at) ON title_research_runs TO kw_api;
GRANT SELECT,INSERT ON title_research_runs TO kw_contact_worker;
GRANT UPDATE(state,dispatched,live,payload,started_at) ON title_research_runs TO kw_contact_worker;
GRANT SELECT ON title_research_runs TO kw_contact_reader;
ALTER TABLE title_research_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_title_worker ON title_research_runs;
CREATE POLICY kw_title_worker ON title_research_runs FOR ALL TO kw_contact_worker
 USING (true) WITH CHECK (EXISTS (SELECT 1 FROM lead_request_results r
 WHERE r.request_id=title_research_runs.request_id AND r.entity_id=title_research_runs.company_id));
-- P4.4 execution ledger: worker only. Results are private and cleared after the run.
GRANT SELECT,INSERT ON title_research_attempts TO kw_contact_worker;
GRANT UPDATE(state,remaining,result,updated_at) ON title_research_attempts TO kw_contact_worker;
ALTER TABLE title_research_attempts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_title_attempt_worker ON title_research_attempts;
CREATE POLICY kw_title_attempt_worker ON title_research_attempts FOR ALL TO kw_contact_worker
 USING (true) WITH CHECK (EXISTS (SELECT 1 FROM lead_request_results r
 WHERE r.request_id=title_research_attempts.request_id AND r.entity_id=title_research_attempts.company_id));
DROP POLICY IF EXISTS kw_title_read ON title_research_runs;
CREATE POLICY kw_title_read ON title_research_runs FOR SELECT TO kw_api,kw_contact_reader
 USING (expires_at>CURRENT_TIMESTAMP AND EXISTS (SELECT 1 FROM entities e WHERE e.id=company_id));

-- Private sales projection (mirrors lead_engine.sales_policies).
DO $$ BEGIN
      IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_sales_api') THEN
        CREATE ROLE kw_sales_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
      END IF;
      END $$;
ALTER ROLE kw_sales_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
GRANT USAGE ON SCHEMA public TO kw_sales_api;
REVOKE ALL ON sales_members FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT,UPDATE ON sales_members TO kw_sales_api;
ALTER TABLE sales_members ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_members;
CREATE POLICY kw_sales_scope ON sales_members FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR subject=current_setting('kw.sales_subject', true))) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR subject=current_setting('kw.sales_subject', true)));
REVOKE ALL ON sales_imports FROM PUBLIC,kw_sales_api;
GRANT SELECT ON sales_imports TO kw_sales_api;
ALTER TABLE sales_imports ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_imports;
CREATE POLICY kw_sales_scope ON sales_imports FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR current_setting('kw.sales_subject', true) IS NOT NULL)) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR current_setting('kw.sales_subject', true) IS NOT NULL));
REVOKE ALL ON sales_accounts FROM PUBLIC,kw_sales_api;
GRANT SELECT ON sales_accounts TO kw_sales_api;
GRANT UPDATE(approved,assignee,priority,stage,version,updated_at) ON sales_accounts TO kw_sales_api;
ALTER TABLE sales_accounts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_accounts;
CREATE POLICY kw_sales_scope ON sales_accounts FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR (assignee=current_setting('kw.sales_subject', true) AND active AND approved))) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR (assignee=current_setting('kw.sales_subject', true) AND active AND approved)));
REVOKE ALL ON sales_contacts FROM PUBLIC,kw_sales_api;
GRANT SELECT ON sales_contacts TO kw_sales_api;
GRANT UPDATE(approved) ON sales_contacts TO kw_sales_api;
ALTER TABLE sales_contacts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_contacts;
CREATE POLICY kw_sales_scope ON sales_contacts FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR (active AND approved AND expires_on >= CURRENT_DATE::text AND EXISTS (SELECT 1 FROM sales_accounts a WHERE a.id=sales_contacts.account_id AND a.assignee=current_setting('kw.sales_subject', true) AND a.active AND a.approved)))) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR (active AND approved AND expires_on >= CURRENT_DATE::text AND EXISTS (SELECT 1 FROM sales_accounts a WHERE a.id=sales_contacts.account_id AND a.assignee=current_setting('kw.sales_subject', true) AND a.active AND a.approved))));
REVOKE ALL ON sales_blocks FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT ON sales_blocks TO kw_sales_api;
ALTER TABLE sales_blocks ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_blocks;
CREATE POLICY kw_sales_scope ON sales_blocks FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR current_setting('kw.sales_subject', true) IS NOT NULL)) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR current_setting('kw.sales_subject', true) IS NOT NULL));
REVOKE ALL ON sales_activities FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT ON sales_activities TO kw_sales_api;
ALTER TABLE sales_activities ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_activities;
CREATE POLICY kw_sales_scope ON sales_activities FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR (actor=current_setting('kw.sales_subject', true) AND EXISTS (SELECT 1 FROM sales_accounts a WHERE a.id=sales_activities.account_id AND a.assignee=current_setting('kw.sales_subject', true) AND a.active AND a.approved)))) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR (actor=current_setting('kw.sales_subject', true) AND EXISTS (SELECT 1 FROM sales_accounts a WHERE a.id=sales_activities.account_id AND a.assignee=current_setting('kw.sales_subject', true) AND a.active AND a.approved))));
REVOKE ALL ON sales_tasks FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT,UPDATE ON sales_tasks TO kw_sales_api;
ALTER TABLE sales_tasks ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_tasks;
CREATE POLICY kw_sales_scope ON sales_tasks FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR (assignee=current_setting('kw.sales_subject', true) AND EXISTS (SELECT 1 FROM sales_accounts a WHERE a.id=sales_tasks.account_id AND a.assignee=current_setting('kw.sales_subject', true) AND a.active AND a.approved)))) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR (assignee=current_setting('kw.sales_subject', true) AND EXISTS (SELECT 1 FROM sales_accounts a WHERE a.id=sales_tasks.account_id AND a.assignee=current_setting('kw.sales_subject', true) AND a.active AND a.approved))));
REVOKE ALL ON sales_audit FROM PUBLIC,kw_sales_api;
GRANT INSERT ON sales_audit TO kw_sales_api;
ALTER TABLE sales_audit ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_audit;
CREATE POLICY kw_sales_scope ON sales_audit FOR ALL TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR actor=current_setting('kw.sales_subject', true))) WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR actor=current_setting('kw.sales_subject', true)));
REVOKE ALL ON sales_correction_reviews FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT ON sales_correction_reviews TO kw_sales_api;
ALTER TABLE sales_correction_reviews ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_scope ON sales_correction_reviews;
CREATE POLICY kw_sales_scope ON sales_correction_reviews FOR ALL TO kw_sales_api USING (current_setting('kw.sales_owner', true) = '1') WITH CHECK (current_setting('kw.sales_owner', true) = '1');
DO $$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_api') THEN GRANT SELECT(subject,active) ON sales_members TO kw_api; END IF; END $$;
DROP POLICY IF EXISTS kw_sales_membership_lookup ON sales_members;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='kw_api') THEN
        CREATE POLICY kw_sales_membership_lookup ON sales_members FOR SELECT TO kw_api USING (true);
        END IF; END $$;

-- Append-only sales accountability projection.
REVOKE ALL ON sales_outreach_completions FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT ON sales_outreach_completions TO kw_sales_api;
ALTER TABLE sales_outreach_completions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_read ON sales_outreach_completions;
DROP POLICY IF EXISTS kw_sales_insert ON sales_outreach_completions;
CREATE POLICY kw_sales_read ON sales_outreach_completions FOR SELECT TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR EXISTS (SELECT 1 FROM sales_activities a WHERE a.id=sales_outreach_completions.activity_id AND a.actor=current_setting('kw.sales_subject', true))));
CREATE POLICY kw_sales_insert ON sales_outreach_completions FOR INSERT TO kw_sales_api WITH CHECK ((current_setting('kw.sales_owner', true) = '1' OR EXISTS (SELECT 1 FROM sales_activities a WHERE a.id=sales_outreach_completions.activity_id AND a.actor=current_setting('kw.sales_subject', true))));
REVOKE ALL ON sales_activity_reads FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT ON sales_activity_reads TO kw_sales_api;
ALTER TABLE sales_activity_reads ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_read ON sales_activity_reads;
DROP POLICY IF EXISTS kw_sales_insert ON sales_activity_reads;
CREATE POLICY kw_sales_read ON sales_activity_reads FOR SELECT TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' AND reviewer=current_setting('kw.sales_subject', true)));
CREATE POLICY kw_sales_insert ON sales_activity_reads FOR INSERT TO kw_sales_api WITH CHECK ((current_setting('kw.sales_owner', true) = '1' AND reviewer=current_setting('kw.sales_subject', true)));
REVOKE ALL ON sales_activity_feedback FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT ON sales_activity_feedback TO kw_sales_api;
ALTER TABLE sales_activity_feedback ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_sales_read ON sales_activity_feedback;
DROP POLICY IF EXISTS kw_sales_insert ON sales_activity_feedback;
CREATE POLICY kw_sales_read ON sales_activity_feedback FOR SELECT TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR EXISTS (SELECT 1 FROM sales_activities a WHERE a.id=sales_activity_feedback.activity_id AND a.actor=current_setting('kw.sales_subject', true))));
CREATE POLICY kw_sales_insert ON sales_activity_feedback FOR INSERT TO kw_sales_api WITH CHECK ((current_setting('kw.sales_owner', true) = '1' AND author=current_setting('kw.sales_subject', true)));

-- Sales employee identity isolation.
REVOKE ALL ON sales_employee_credentials FROM PUBLIC,kw_sales_api;
GRANT SELECT,INSERT,UPDATE ON sales_employee_credentials TO kw_sales_api;
ALTER TABLE sales_employee_credentials ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS kw_auth_read ON sales_employee_credentials;
DROP POLICY IF EXISTS kw_auth_insert ON sales_employee_credentials;
DROP POLICY IF EXISTS kw_auth_update ON sales_employee_credentials;
CREATE POLICY kw_auth_read ON sales_employee_credentials FOR SELECT TO kw_sales_api USING ((current_setting('kw.sales_owner', true) = '1' OR subject=current_setting('kw.sales_auth_subject',true) OR email=nullif(current_setting('kw.sales_auth_email',true),'') OR invite_digest=nullif(current_setting('kw.sales_auth_invite',true),'')));
CREATE POLICY kw_auth_insert ON sales_employee_credentials FOR INSERT TO kw_sales_api WITH CHECK (current_setting('kw.sales_owner', true) = '1');
CREATE POLICY kw_auth_update ON sales_employee_credentials FOR UPDATE TO kw_sales_api USING (current_setting('kw.sales_owner', true) = '1' OR subject=current_setting('kw.sales_auth_subject',true)) WITH CHECK (current_setting('kw.sales_owner', true) = '1' OR subject=current_setting('kw.sales_auth_subject',true));

-- Owner graph: append-only revisions, no grants to employee/core/import roles.
DO $$ BEGIN IF to_regclass('public.sales_graph_connections') IS NOT NULL THEN
    REVOKE ALL ON public.sales_graph_connections FROM PUBLIC,kw_sales_api;
    GRANT SELECT,INSERT ON public.sales_graph_connections TO kw_sales_api;
    ALTER TABLE public.sales_graph_connections ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS kw_graph_owner ON public.sales_graph_connections;
    CREATE POLICY kw_graph_owner ON public.sales_graph_connections FOR ALL TO kw_sales_api USING (current_setting('kw.sales_owner',true)='1') WITH CHECK (current_setting('kw.sales_owner',true)='1');
END IF; END $$;

-- Private graph: owner reads only, immutable binary archive not exposed.
DO $$ BEGIN
    IF to_regclass('public.market_research_versions') IS NOT NULL THEN
        REVOKE ALL ON public.market_research_versions FROM PUBLIC,kw_sales_api;
        GRANT SELECT ON public.market_research_versions TO kw_sales_api;
        ALTER TABLE public.market_research_versions ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS kw_market_owner ON public.market_research_versions;
        CREATE POLICY kw_market_owner ON public.market_research_versions FOR SELECT TO kw_sales_api USING (current_setting('kw.sales_owner',true)='1');
        REVOKE ALL ON public.market_research_nodes FROM PUBLIC,kw_sales_api;
        GRANT SELECT ON public.market_research_nodes TO kw_sales_api;
        ALTER TABLE public.market_research_nodes ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS kw_market_owner ON public.market_research_nodes;
        CREATE POLICY kw_market_owner ON public.market_research_nodes FOR SELECT TO kw_sales_api USING (current_setting('kw.sales_owner',true)='1');
        REVOKE ALL ON public.market_research_claims FROM PUBLIC,kw_sales_api;
        GRANT SELECT ON public.market_research_claims TO kw_sales_api;
        ALTER TABLE public.market_research_claims ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS kw_market_owner ON public.market_research_claims;
        CREATE POLICY kw_market_owner ON public.market_research_claims FOR SELECT TO kw_sales_api USING (current_setting('kw.sales_owner',true)='1');
        REVOKE ALL ON public.market_research_archives FROM PUBLIC,kw_sales_api;
        ALTER TABLE public.market_research_archives ENABLE ROW LEVEL SECURITY;
    END IF;
END $$;

DO $$ BEGIN IF to_regclass('public.sales_studio_runs') IS NOT NULL THEN
    REVOKE ALL ON public.sales_studio_runs FROM PUBLIC,kw_sales_api;
    GRANT SELECT,INSERT,UPDATE ON public.sales_studio_runs TO kw_sales_api;
    ALTER TABLE public.sales_studio_runs ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS kw_studio_owner ON public.sales_studio_runs;
    CREATE POLICY kw_studio_owner ON public.sales_studio_runs FOR ALL TO kw_sales_api USING (current_setting('kw.sales_owner',true)='1' AND actor=nullif(current_setting('kw.sales_subject',true),'')) WITH CHECK (current_setting('kw.sales_owner',true)='1' AND actor=nullif(current_setting('kw.sales_subject',true),''));
END IF; END $$;

DO $$ BEGIN IF to_regclass('public.sales_studio_evidence') IS NOT NULL THEN
    REVOKE ALL ON public.sales_studio_evidence FROM PUBLIC,kw_sales_api;
    GRANT SELECT,INSERT,UPDATE ON public.sales_studio_evidence TO kw_sales_api;
    ALTER TABLE public.sales_studio_evidence ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS kw_studio_owner ON public.sales_studio_evidence;
    CREATE POLICY kw_studio_owner ON public.sales_studio_evidence FOR ALL TO kw_sales_api USING (current_setting('kw.sales_owner',true)='1' AND actor=nullif(current_setting('kw.sales_subject',true),'')) WITH CHECK (current_setting('kw.sales_owner',true)='1' AND actor=nullif(current_setting('kw.sales_subject',true),''));
END IF; END $$;
