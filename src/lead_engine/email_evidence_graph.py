"""Typed private graph over the canonical relational evidence store.

The graph is a read-time view of persisted claims, snapshots, sources,
reviewed identity associations, derived patterns and validation receipts.
An inferred address is never written to canonical observed facts.
"""
import json
from urllib.parse import urlsplit
from sqlalchemy import select
from .store import claims,entities,key
from .professional import fresh
from .contact_policy import claim_allowed
from .email_intelligence import evidence,usable

def build(store,c,projection,request_id):
    cid=projection['company_id']
    if store.blocked(c,cid) or projection.get('status')!='evaluated':return {'nodes':[],'edges':[],'mode':'relational_evidence_projection'}
    nodes={};edges={}
    def node(ident,kind,**props):
        nodes.setdefault(ident,{'id':ident,'kind':kind,**props})
        return ident
    def edge(subject,relationship,obj,*,refs=(),classification=None,at=None):
        ident=key('edge',[subject,relationship,obj,sorted(set(refs))])
        edges.setdefault(ident,{'id':ident,'subject':subject,'relationship':relationship,'object':obj,'evidence_ids':sorted(set(refs)),'classification':classification,'observed_at':at})
    run=node(request_id,'ResearchRun',mode='request_projection')
    company=node(cid,'Company',name=projection['company'])
    official=set(projection.get('reviewed_website_domains',[]))
    def ev(record):
        claim_id=record.get('claim_id')
        if not claim_id:return None
        row=c.execute(select(claims).where(claims.c.id==claim_id)).mappings().first()
        if not row or store.blocked(c,row['subject_id'],row['object_id']) or not claim_allowed(c,row):return None
        data=evidence(c,row)
        loc=data['locator'];host=urlsplit(data['url']).hostname or ''
        method='ocr' if 'OCR' in loc else 'json_ld' if 'JSON-LD' in loc else 'pdf_text' if loc.startswith('page ') else 'html' if loc.startswith('HTML') else 'http_redirect_metadata' if 'HTTP Location' in loc else 'reviewed_source_record'
        n=node(claim_id,'Evidence',source_url=data['url'],source_publisher=data['publisher'],
               source_category='reviewed_official_website' if host.removeprefix('www.') in official else 'approved_source',
               publication_date=data['published_on'],retrieved_at=data['observed_at'],locator=loc,
               extraction_method=method,origin_family=data['origin_family'],origin_status=data['origin_status'],
               status=row['status'],predicate=row['predicate'],subject_id=row['subject_id'],object_id=row['object_id'])
        doc=node(key('source_document',[row['snapshot_id'],data['url']]),'SourceDocument',
                 url=data['url'],content_sha256=data['snapshot_hash'],snapshot_id=row['snapshot_id'],publisher=data['publisher'])
        edge(n,'PUBLISHED_IN',doc,refs=[claim_id],classification=row['status'],at=data['observed_at'])
        for receipt in data.get('research_provenance',[]):
            if receipt['research_run_id']==request_id:edge(n,'DISCOVERED_DURING',run,refs=[claim_id],classification=receipt['mode'],at=receipt['retrieved_at'])
        return n
    def evidence_ids(records):
        return [v for r in records if (v:=ev(r))]
    def claim_refs(ids):
        return evidence_ids([{'claim_id':i} for i in ids])
    def entity_company(ident):
        if store.blocked(c,ident):return None
        label=c.execute(select(entities.c.label).where(entities.c.id==ident,entities.c.kind=='legal_entity')).scalar_one_or_none()
        return node(ident,'Company',name=label) if label else None
    for context in projection.get('corporate_identity_context',[]):
        ref=ev(context['evidence'])
        if not ref:continue
        for rel in context.get('relationships',[]):
            related=rel.get('related_company_id')
            if not related or rel.get('resolution_status')!='exact_registered_entity':continue
            other=entity_company(related)
            if not other:continue
            if rel['kind']=='subsidiary_of':edge(company,'SUBSIDIARY_OF',other,refs=[ref],classification='reviewed_corporate_observation',at=context['evidence']['observed_at'])
            elif rel['kind']=='parent_of':edge(other,'SUBSIDIARY_OF',company,refs=[ref],classification='reviewed_corporate_observation',at=context['evidence']['observed_at'])
    domain_nodes={}
    for d in projection['domains']:
        domain=d['domain'];dn=node(key('mail_domain',domain),'Domain',name=domain)
        domain_nodes[domain]=dn;refs=evidence_ids(d['evidence'])
        edge(company,'USES_DOMAIN',dn,refs=refs,classification='reviewed_exact_employer')
        validation=d.get('validation',{})
        if validation.get('mode')=='live' and validation.get('checked_at'):
            vn=node(key('domain_validation',[domain,validation['checked_at']]),'ValidationResult',scope='domain_routing',**validation)
            edge(dn,'VERIFIED_BY',vn,refs=refs,classification='domain_only',at=validation['checked_at'])
    patterns={}
    def add_pattern(p):
        marker=(p['domain'],p['pattern'],p.get('business_unit'),p.get('region'))
        if marker in patterns:return patterns[marker]
        pn=node(key('email_pattern',[cid,*marker]),'EmailPattern',domain=p['domain'],pattern=p['pattern'],
                business_unit=p.get('business_unit'),region=p.get('region'),confidence=p['confidence'],support_count=p['support_count'],consistency=p['consistency'],
                independent_origin_families=p['independent_origin_families'])
        patterns[marker]=pn
        refs=claim_refs(p['evidence_ids'])
        for ref in refs:edge(pn,'SUPPORTED_BY',ref,refs=[ref],classification='observed_pattern_example')
        return pn
    for p in projection.get('patterns',[]):add_pattern(p)
    for p in projection['people']:
        pid=p['person_id']
        if store.blocked(c,pid,cid):continue
        person=node(pid,'Professional',name=p['professional_name'],canonical_person_id=p.get('canonical_person_id',pid))
        role=p.get('employment_evidence')
        if role and (r:=ev(role)):edge(person,'WORKS_FOR',company,refs=[r],classification='reviewed_current_role',at=role.get('observed_at'))
        identity=p.get('identity_reconciliation',{})
        for alias in identity.get('equivalent_person_ids',[]):
            if alias==pid or store.blocked(c,alias):continue
            alias_node=node(alias,'Professional',name=p['professional_name'])
            refs=claim_refs(identity.get('identity_evidence_ids',[]))
            if refs:edge(person,'SAME_PROFESSIONAL_AS',alias_node,refs=refs,classification='reviewed_profile_name_employer_role_agree')
        # A stale claim alone is not proof of departure. Require the explicit
        # reviewed departure claim on the same employer relationship.
        histories=c.execute(select(claims).where(claims.c.subject_id==pid,claims.c.predicate=='works_at',claims.c.status=='retracted',claims.c.valid_to.is_not(None)).limit(50)).mappings()
        for h in histories:
            old=h['object_id']
            if not old or store.blocked(c,pid,old) or not claim_allowed(c,h):continue
            departure=[]
            for dep in c.execute(select(claims).where(claims.c.subject_id==pid,claims.c.object_id==old,claims.c.predicate=='professional_departure',claims.c.status=='accepted')).mappings():
                value=json.loads(dep['value_json'])
                if claim_allowed(c,dep) and value.get('explicit_departure') is True:departure.append(dep['id'])
            old_company=entity_company(old)
            if departure and old_company:
                refs=claim_refs([h['id'],*departure])
                if refs:edge(person,'PREVIOUSLY_WORKED_FOR',old_company,refs=refs,classification='reviewed_departure',at=h['valid_to'])
        for pattern in p.get('learned_company_patterns',[]):add_pattern(pattern)
        seen=set();observed_nodes=[]
        for candidate in p.get('observed_professional_emails',[])+p.get('inferred_email_candidates',[]):
            address=candidate.get('email')
            if not address or address in seen:continue
            seen.add(address)
            inferred=candidate.get('status')=='inferred'
            classification=candidate['classification']
            en=node(key('email_address',[cid,address]),'EmailAddress',address=address)
            refs=claim_refs(candidate.get('pattern_evidence_ids',[])) if inferred else evidence_ids(candidate.get('evidence',[]))
            edge(person,'HAS_INFERRED_CANDIDATE' if inferred else 'HAS_OBSERVED_EMAIL',en,refs=refs,classification=classification)
            for ref in refs:edge(en,'SUPPORTED_BY',ref,refs=[ref],classification=classification)
            dom=candidate.get('domain') or address.rsplit('@',1)[-1]
            if dom in domain_nodes:
                drefs=evidence_ids(candidate.get('domain_evidence',[]))
                edge(person,'ASSOCIATED_WITH_DOMAIN',domain_nodes[dom],refs=drefs,classification=classification)
            marker=(dom,candidate.get('pattern'),candidate.get('business_unit'),candidate.get('region'))
            if inferred and marker in patterns:edge(en,'FOLLOWS_PATTERN',patterns[marker],refs=refs,classification=classification)
            if not inferred:observed_nodes.append((en,refs))
            assessment=candidate.get('mailbox_assessment')
            if not inferred and assessment and assessment.get('contact_mailbox_provider') and assessment.get('contact_mailbox_checked_at'):
                v=node(key('mailbox_validation',[en,assessment['contact_mailbox_provider'],assessment['contact_mailbox_checked_at']]),'ValidationResult',scope='provider_mailbox_assessment',**assessment)
                edge(en,'VERIFIED_BY',v,refs=refs,classification='provider_assessment_not_ownership_proof',at=assessment['contact_mailbox_checked_at'])
        if len(observed_nodes)>1:
            for en,refs in observed_nodes:
                for other,other_refs in observed_nodes:
                    if other!=en:
                        for ref in other_refs:edge(en,'CONTRADICTED_BY',ref,refs=[ref],classification='conflicting_current_address_association')
    return {'nodes':list(nodes.values()),'edges':list(edges.values()),'mode':'relational_evidence_projection','inferences_persisted_as_facts':False}
