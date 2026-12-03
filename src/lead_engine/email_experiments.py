"""Reproducible *warm-graph projection* experiments on already reviewed evidence.

No network, no truth file, no contact guesses fed back into the graph. The
original observed-only projection is the baseline. This is NOT a cold-start
acquisition experiment: shared document, identity and domain evidence must
be reacquired independently to measure those acquisition-stage ablations.
"""
import json,re,time
from pathlib import Path
from .contact_benchmark import read_json,write_private,sha
from .email_intelligence import project,locked
from .contact_export import project_company
from .demand import LeadRequest
from .titles import CONCEPTS
from .store import Store

METHODS={'pattern','generation','reverse','ranking','dns_cache'}
UNMEASURED=['document_mining','domain_discovery','cross_publisher_entity_resolution','graph_reuse','live_reverse_search']

def inputs(obj,exclude=None):
    if set(obj)!={'cohort','items'} or not isinstance(obj['cohort'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',obj['cohort']):raise ValueError('Invalid projection manifest')
    rows=obj['items']
    if not isinstance(rows,list) or not 1<=len(rows)<=100:raise ValueError('Projection target budget')
    seen=set()
    for r in rows:
        if set(r)!={'id','company_id','person_id'} or not isinstance(r['id'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',r['id']) or r['id'] in seen:raise ValueError('Target IDs only; no email truth in inputs')
        if not re.fullmatch(r'legal_entity:[a-f0-9]{32}',r['company_id']) or not re.fullmatch(r'person:[a-f0-9]{32}',r['person_id']):raise ValueError('Canonical graph IDs required')
        seen.add(r['id'])
    if exclude and {r['company_id'] for r in rows}&{r['company_id'] for r in inputs(exclude)}:raise ValueError('Company overlap across evaluation cohorts')
    return rows

def run(store,manifest,*,exclude=None):
    rows=inputs(manifest,exclude)
    variants={'baseline_observed_only':None,'full':METHODS}
    variants.update({'without_'+m:METHODS-{m} for m in sorted(METHODS)})
    out={name:{'cohort':manifest['cohort'],'mode':'warm_graph_projection','experiment':name,'unmeasured_acquisition_ablations':UNMEASURED,'items':[]} for name in variants}
    with store.engine.begin() as c:
        locked(c)
        # One consistent evidence transaction; no label, network or graph writes.
        if c.dialect.name=='postgresql':
            # The production locks block changes to source permission and suppressions.
            # A private frozen snapshot is still required for rigorous experiments.
            pass
        for row in rows:
            body=LeadRequest(count=1,request_key='email-benchmark',only_new=False,title_ids=list(CONCEPTS),account_ids=[row['company_id']],contacts_per_company=3)
            for name,methods in variants.items():
                started=time.monotonic();candidates=[]
                if methods is None:
                    items=project_company(store,c,row['company_id'],body,'benchmark',enhanced=False,person_id=row['person_id'])
                    selected=next((x for x in items if x['canonical_person_id']==row['person_id']),None)
                    if selected and selected['contact_email_address']:
                        refs=json.loads(selected['field_evidence_refs'])
                        candidates=[{'email':selected['contact_email_address'],'status':'observed','classification':'legacy_observed_only',
                            'evidence':[refs['contact_email_address']] if 'contact_email_address' in refs else [],
                            'domain_evidence':[refs['company_domain']] if 'company_domain' in refs else [],
                            'mailbox_verification':selected['contact_email_address_status'],
                            'domain_validation':{'status':'NOT_CHECKED','mode':'legacy'}}]
                else:
                    p=project(store,c,row['company_id'],body,include_mailbox=True,methods=methods,target_person_id=row['person_id'])
                    selected=next((x for x in p['people'] if x['person_id']==row['person_id']),None)
                    if selected:candidates=selected['ranked_candidates']
                out[name]['items'].append({'id':row['id'],'ranked_candidates':candidates,'duration_seconds':round(time.monotonic()-started,6),'cost_cents':0})
    return out

def main():
    import argparse
    p=argparse.ArgumentParser(description='Run private warm-graph projection comparisons; no truth input')
    p.add_argument('--inputs',required=True,type=Path);p.add_argument('--exclude-cohort',type=Path);p.add_argument('--output-dir',required=True,type=Path)
    p.add_argument('--confirm-private-frozen-graph',action='store_true');a=p.parse_args()
    if not a.confirm_private_frozen_graph:raise PermissionError('Use a private frozen graph snapshot')
    if a.output_dir.exists():raise FileExistsError('Refuse to replace an experiment')
    manifest=read_json(a.inputs)
    result=run(Store(create_schema=False),manifest,exclude=read_json(a.exclude_cohort) if a.exclude_cohort else None)
    a.output_dir.mkdir(mode=0o700,parents=True,exist_ok=False)
    for name,obj in result.items():
        obj['inputs_sha256']=sha(a.inputs)
        path=a.output_dir/(name+'.json');write_private(path,obj)
        write_private(a.output_dir/(name+'.freeze.json'),{'predictions_sha256':sha(path)})
    print(json.dumps({'mode':'warm_graph_projection','targets':len(manifest['items']),'experiments':sorted(result),'unmeasured_acquisition_ablations':UNMEASURED}))
if __name__=='__main__':main()
