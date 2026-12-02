"""Non-destructive, exact-employer professional identity reconciliation.

A common name is not sufficient. A reviewed professional profile, the same
normalized name and the same current title must all agree. Source-specific
person IDs and supporting claims remain intact for audit and correction.
"""
from collections import defaultdict
import json
from sqlalchemy import select
from .store import claims
from .titles import linkedin_reference,normalized
from .email_patterns import person_token

def groups(store,c,company_id,roles):
    from .email_intelligence import usable
    profiles=defaultdict(set);refs=defaultdict(set)
    if roles:
        for r in c.execute(select(claims).where(claims.c.object_id==company_id,claims.c.subject_id.in_(roles),claims.c.predicate=='professional_profile',claims.c.status=='accepted')).mappings():
            if not usable(c,r) or store.blocked(c,r['subject_id'],company_id):continue
            val=json.loads(r['value_json'])
            if not isinstance(val,dict) or val.get('identity_reviewed') is not True:continue
            url=linkedin_reference(val.get('url'))
            if url:profiles[r['subject_id']].add(url);refs[r['subject_id']].add(r['id'])
    names=defaultdict(set);profile_names=defaultdict(set);conflicts=set()
    for pid,role in roles.items():
        name=person_token(role['name']);names[name].add(pid)
        if len(profiles[pid])>1:conflicts.add(pid)
        for url in profiles[pid]:profile_names[url].add(name)
    for pid in roles:
        if any(len(profile_names[u])>1 for u in profiles[pid]):conflicts.add(pid)
    out={}
    for pids in names.values():
        members=sorted(pids)
        if len(members)>1:
            same_profile=all(len(profiles[pid])==1 for pid in members) and len(set.union(*(profiles[pid] for pid in members)))==1
            same_title=len({normalized(roles[pid]['title']) for pid in members})==1
            if not same_profile or not same_title or pids&conflicts:conflicts.update(pids)
        cluster=members if len(members)>1 and not pids&conflicts else None
        for pid in members:
            equivalent=cluster or [pid]
            out[pid]={'canonical_person_id':equivalent[0],'equivalent_person_ids':equivalent,
                      'identity_evidence_ids':sorted(set.union(*(refs[p] for p in equivalent))),
                      'identity_confidence':'reviewed_profile_name_employer_role_agree' if len(equivalent)>1 else 'reviewed_source_scoped_identity'}
    return out,conflicts
