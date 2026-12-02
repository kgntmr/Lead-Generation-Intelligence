"""Evaluate private, frozen observations without leaking labels into research.

This evaluator consumes actual run outputs, not fabricated provider results.
It reports historical exact agreement separately from independent current truth.
Missing truth is unevaluable, not an incorrect prediction.
"""
import json,math
from pathlib import Path
from .contact_benchmark import sha,read_json,write_private,wilson
from .enrichment import normalize_email

def evaluate(predictions,truth):
    if predictions.get('cohort')!=truth.get('cohort'):raise ValueError('Cohort mismatch')
    labels={x['id']:x for x in truth['items']}
    rows=predictions['items'];ids=[x['id'] for x in rows]
    if len(set(ids))!=len(ids) or set(ids)-set(labels):raise ValueError('Invalid prediction IDs')
    totals={'targets':len(labels),'returned':0,'observed':0,'inferred':0,'independent_truth':0,'evaluable_top1':0,'top1_correct':0,'top3_correct':0,'independent_mailbox_positive':0,'evaluable_returned':0,'evidence_complete':0,'dns_completed':0}
    times=[];costs=[]
    for target,r in labels.items():
        p=next((x for x in rows if x['id']==target),{})
        candidates=p.get('ranked_candidates',[])[:3]
        addresses=[normalize_email(x.get('email','')) for x in candidates]
        current={normalize_email(x) for x in r.get('independently_established_current_emails',[]) if normalize_email(x)}
        if current:
            totals['independent_truth']+=1
            if candidates:
                totals['evaluable_top1']+=1;totals['evaluable_returned']+=1
                totals['top1_correct']+=addresses[0] in current
                totals['top3_correct']+=bool(set(addresses)&current)
        if candidates:
            totals['returned']+=1;top=candidates[0]
            totals['observed']+=top.get('status')=='observed';totals['inferred']+=top.get('status')=='inferred'
            totals['evidence_complete']+=bool(top.get('domain_evidence') and (top.get('evidence') or top.get('pattern_evidence_ids')))
            totals['dns_completed']+=top.get('domain_validation',{}).get('mode')=='live' and top['domain_validation']['status'] in {'MAIL_ROUTING_PRESENT','NO_MAIL_SERVICE','DOMAIN_NOT_FOUND'}
            totals['independent_mailbox_positive']+=top.get('status')=='observed' and top.get('mailbox_verification')=='deliverable' and bool(top.get('mailbox_assessment',{}).get('contact_mailbox_provider'))
        if isinstance(p.get('duration_seconds'),(int,float)) and p['duration_seconds']>=0:times.append(p['duration_seconds'])
        if isinstance(p.get('cost_cents'),(int,float)) and p['cost_cents']>=0:costs.append(p['cost_cents'])
    n=totals['independent_truth'];e=totals['evaluable_top1']
    return {'cohort':predictions['cohort'],'mode':predictions.get('mode'),'counts':totals,
            'top1_accuracy_on_returned_with_truth':totals['top1_correct']/e if e else None,
            'top1_recall_on_independent_truth':totals['top1_correct']/n if n else None,
            'top3_recall_on_independent_truth':totals['top3_correct']/n if n else None,
            'top1_ci95':wilson(totals['top1_correct'],e),
            'unevaluable_without_current_truth':len(labels)-n,
            'mean_duration_seconds':sum(times)/len(times) if times else None,'duration_sample_size':len(times),
            'mean_cost_cents':sum(costs)/len(costs) if costs else None,'cost_sample_size':len(costs),
            'unresolved':len(labels)-totals['returned']}

def evaluate_frozen(prediction_path,receipt_path,truth_path):
    receipt=read_json(receipt_path)
    if sha(prediction_path)!=receipt['predictions_sha256']:raise ValueError('Predictions changed after freeze')
    return evaluate(read_json(prediction_path),read_json(truth_path))

def main():
    import argparse
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='command',required=True)
    f=sub.add_parser('freeze');f.add_argument('predictions');f.add_argument('receipt')
    e=sub.add_parser('evaluate');e.add_argument('predictions');e.add_argument('receipt');e.add_argument('truth')
    a=p.parse_args()
    if a.command=='freeze':
        write_private(a.receipt,{'predictions_sha256':sha(a.predictions)})
    else:print(json.dumps(evaluate_frozen(a.predictions,a.receipt,a.truth),indent=2))
if __name__=='__main__':main()
