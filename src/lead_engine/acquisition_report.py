"""Compare a complete, frozen acquisition matrix, never research from labels."""
from pathlib import Path
from .contact_benchmark import read_json,sha
from .acquisition_experiments import VARIANTS,validate_manifest
from .email_evaluation import evaluate

def deltas(full,other):
    out={}
    for metric,f in full['metrics'].items():
        b=other['metrics'][metric]
        # Distinguish a changed evaluable population from an equal-sized
        # denominator. Rates are descriptive, not causal estimates.
        out[metric]={'full':f,'comparison':b,'difference_percentage_points':
                     round(100*(f['rate']-b['rate']),8) if f['rate'] is not None and b['rate'] is not None else None,
                     'denominators_equal':f['denominator']==b['denominator']}
    return out

def compare(root,truth_path):
    root=Path(root)
    manifest_path=root/'manifest.json'
    manifest=read_json(manifest_path);validate_manifest(manifest)
    input_sha=sha(manifest_path)
    iso=read_json(root/'isolation.json')
    modes=iso['modes']
    if modes not in (['cold'],['cold','warm']):raise ValueError('Invalid start conditions')
    if iso['method_variants']!={k:sorted(v) for k,v in VARIANTS.items()}:raise ValueError('Experiment matrix changed')
    ids={r['id'] for r in manifest['items']}
    all_predictions={}
    execution_modes=set();protocols=set()
    # Read and validate all frozen outputs BEFORE opening adjudication labels.
    for mode in modes:
        for variant,disabled in VARIANTS.items():
            folder=root/(mode+'_'+variant)
            pp=folder/'predictions.json';receipt=read_json(folder/'freeze.json')
            if sha(pp)!=receipt['predictions_sha256']:raise ValueError('Predictions changed after freeze')
            p=read_json(pp)
            if p.get('input_sha256')!=input_sha or p.get('cohort')!=manifest['cohort'] or p.get('experiment')!=variant or p.get('start_condition')!=mode or p.get('disabled_methods')!=sorted(disabled):
                raise ValueError('Frozen experiment identity mismatch')
            row_ids=[r['id'] for r in p['items']]
            if len(row_ids)!=len(ids) or set(row_ids)!=ids:raise ValueError('Incomplete target set')
            if p.get('mode') not in {'source_replay','live_acquisition'}:raise ValueError('Invalid acquisition mode')
            execution_modes.add(p['mode'])
            files=sorted(folder.glob('round-*.json'))
            receipts=p.get('round_receipts',[])
            if not files or len(files)>manifest['max_rounds'] or receipts!=[{'file':f.name,'sha256':sha(f)} for f in files]:
                raise ValueError('Round receipts missing or modified')
            for n,f in enumerate(files,1):
                r=read_json(f)
                if r.get('round')!=n or r.get('mode')!=p['mode'] or set(r.get('requests',{}))!=ids:
                    raise ValueError('Invalid round receipt')
                protocol=r.get('protocol_sha256')
                if not isinstance(protocol,str) or len(protocol)!=64 or any(ch not in '0123456789abcdef' for ch in protocol):raise ValueError('Missing research protocol fingerprint')
                protocols.add((r['corpus_sha256'],r['approvals_sha256'],protocol))
            all_predictions[mode,variant]=p
    if len(execution_modes)!=1 or len(protocols)!=1:raise ValueError('Incomparable execution modes or source protocols')
    truth=read_json(truth_path)
    if {r['id'] for r in truth['items']}!=ids or len(truth['items'])!=len(ids) or truth.get('cohort')!=manifest['cohort']:
        raise ValueError('Truth cohort mismatch')
    conditions={}
    for mode in modes:
        reports={v:evaluate(all_predictions[mode,v],truth) for v in VARIANTS}
        conditions[mode]={'variants':reports,'baseline_improvement':deltas(reports['full'],reports['baseline_observed_only']),
                          'marginal_effects':{v.removeprefix('without_'):deltas(reports['full'],reports[v]) for v in VARIANTS if v.startswith('without_')}}
    return {'cohort':manifest['cohort'],'execution_mode':next(iter(execution_modes)),'input_sha256':input_sha,'truth_sha256':sha(truth_path),
            'conditions':conditions,'warm_vs_cold_full':deltas(conditions['warm']['variants']['full'],conditions['cold']['variants']['full']) if 'warm' in conditions else None,
            'limitations':['Replay results do not establish live accuracy or mailbox deliverability.','Measured worker duration excludes manual review, source preparation and orchestration outside the worker.','Unmeasured live provider cost is null, not zero.','Different review decisions and evaluable targets can affect observed differences; no causal claim is made.']}
