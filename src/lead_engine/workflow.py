"""Explicit, local evidence intake and contact research; no outbound collection or messages."""
import json
from pathlib import Path
from sqlalchemy import select
from .store import entities, claims, sources, snapshots
from .enrichment import mine_document, document_candidates, infer_candidates, waterfall, rank_candidates
from .qualification import assessment_for
from .ingestion import sha_file
from .intelligence import current


def require_entity(c, ident, kind=None):
    row = c.execute(select(entities).where(entities.c.id == ident)).mappings().one()
    if kind and row['kind'] != kind:
        raise ValueError('Unexpected entity kind')
    return row


def record_relationship(store, c, subject, predicate, target, source_id, path, locator):
    require_entity(c, subject)
    require_entity(c, target)
    snap = store.snapshot(c, source_id, sha_file(path))
    return store.claim(c, subject, predicate, {}, snap, locator, object_id=target)


def contact_research(store, person_id, company_id, first, last, domain, documents, observations=(), *, approved=False):
    """Use operator-supplied approved local documents only; all candidates require review."""
    if not approved:
        raise PermissionError('Explicit named-contact collection approval required')
    with store.engine.begin() as c:
        person = require_entity(c, person_id, 'person')
        if ' '.join(person['label'].casefold().split()) != ' '.join((first+' '+last).casefold().split()):
            raise ValueError('Contact name does not match the reviewed identity')
        require_entity(c, company_id, 'legal_entity')
        if store.blocked(c, person_id, company_id):
            raise PermissionError('Suppressed identity')
        role = c.execute(select(claims).where(claims.c.subject_id == person_id, claims.c.object_id == company_id, claims.c.predicate == 'works_at', claims.c.status == 'accepted')).mappings().all()
        domain_claim = c.execute(select(claims).where(claims.c.subject_id == company_id, claims.c.predicate == 'mail_domain', claims.c.value_json == json.dumps(domain.lower()), claims.c.status == 'accepted')).mappings().all()
        if not any(map(current,role)) or not any(map(current,domain_claim)):
            raise PermissionError('Reviewed employer and mail-domain evidence required')
        source_map = {}
        tasks = []
        for doc in documents:
            source = c.execute(select(sources).where(sources.c.id == doc['source_id'])).mappings().one()
            if not source['approved_local']:
                raise PermissionError('Unapproved source')
            task = (source['id'], str(Path(doc['path'])))
            source_map[task] = source['origin_family']
            tasks.append((doc.get('stage', 'documents'), task))
    # Worker receives only validated local paths and source identifiers. Store writes are serial.
    tiers = {}
    for stage, task in tasks:
        tiers.setdefault(stage, []).append(task)
    def work(task):
        sha, blocks = mine_document(task[1])
        return {'sha': sha, 'candidates': document_candidates(blocks, first, last, domain)}
    results = waterfall(tiers.items(), work, limit=20, max_workers=4)
    candidates = []
    with store.engine.begin() as c:
        if store.blocked(c, person_id, company_id):
            raise PermissionError('Suppressed identity')
        role_now=c.execute(select(claims).where(claims.c.subject_id==person_id,claims.c.object_id==company_id,claims.c.predicate=='works_at')).mappings().all()
        domain_now=c.execute(select(claims).where(claims.c.subject_id==company_id,claims.c.predicate=='mail_domain',claims.c.value_json==json.dumps(domain.lower()))).mappings().all()
        if not any(map(current,role_now)) or not any(map(current,domain_now)):raise PermissionError('Role or domain no longer current')
        for entry in results:
            if entry['status'] != 'completed':
                continue
            task = entry['task']; value = entry['result']
            snap = store.snapshot(c, task[0], value['sha'])
            for candidate in value['candidates']:
                candidate = {**candidate, 'origin_family': source_map[task]}
                store.claim(c, person_id, 'professional_email_candidate', candidate, snap, candidate['locator'], object_id=company_id, status='pending')
                candidates.append(candidate)
    # Pattern input is operator-supplied evidence. Inferences are returned for review only.
    inferred = infer_candidates(first, last, domain, observations)
    candidates.extend(inferred)
    return {'candidates': rank_candidates(candidates), 'documents_completed': sum(x['status'] == 'completed' for x in results), 'documents_failed': sum(x['status'] == 'failed' for x in results), 'mailbox_verification': 'not_tested'}


def lead_report(store, c, limit=100):
    if not 1 <= limit <= 1000:
        raise ValueError('Report limit must be 1–1000')
    rows = c.execute(select(entities).where(entities.c.kind == 'legal_entity').order_by(entities.c.id).limit(limit)).mappings()
    return [{'id': r['id'], 'company': r['label'], **assessment_for(store, c, r['id'])} for r in rows if not store.blocked(c, r['id'])]
