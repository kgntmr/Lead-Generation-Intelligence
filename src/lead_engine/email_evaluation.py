"""Label-separated evaluation of frozen email research outputs.

An absent label is unknown, not a negative. False positives and association
errors require independent adjudication or an explicitly exhaustive truth set.
"""
import json
from .contact_benchmark import sha,read_json,write_private,wilson
from .enrichment import normalize_email
from .mail_routing import valid_domain

def ratio(k,n):return {'numerator':k,'denominator':n,'rate':k/n if n else None}
def addresses(values):return {e for v in values if (e:=normalize_email(v))}
def evaluate(predictions,truth):
    if predictions.get('cohort')!=truth.get('cohort'):raise ValueError('Cohort mismatch')
    labels={x['id']:x for x in truth['items']}
    if len(labels)!=len(truth['items']):raise ValueError('Duplicate truth IDs')
    rows=predictions['items'];mapping={x['id']:x for x in rows}
    if len(mapping)!=len(rows) or set(mapping)-set(labels):raise ValueError('Invalid prediction IDs')
    totals=dict.fromkeys(('returned','observed','inferred','independent_truth','evaluable_top1','top1_correct','top3_correct','evaluable_returned','evidence_complete','dns_completed','independent_mailbox_positive','positive_targets','top3_evaluable','domain_evaluable','domain_correct','identity_adjudicated','identity_incorrect','company_adjudicated','company_incorrect','inference_evaluable','inference_correct','known_negative_returned','known_negative_rejected','true_positive_candidates','false_positive_candidates','published_correct','published_evaluable'),0)
    totals['targets']=len(labels);times=[];costs=[]
    for target,r in labels.items():
        p=mapping.get(target,{})
        candidates=p.get('ranked_candidates',[])[:3]
        current=addresses(r.get('independently_established_current_emails',[]))
        negative=addresses(r.get('independently_rejected_emails',[]))
        exhaustive=r.get('independently_exhaustive_current_emails') is True
        if current&negative:raise ValueError('Contradictory independent labels')
        if current:totals['positive_targets']+=1
        if current or negative or exhaustive:totals['independent_truth']+=1
        def judgement(email):
            if email in current:return True
            if email in negative or (email and exhaustive):return False
            return None
        seen=set();adjudicated=[]
        for x in candidates:
            email=normalize_email(x.get('email',''))
            if not email or email in seen:continue
            seen.add(email);adjudicated.append((x,email,judgement(email)))
        if adjudicated:
            totals['returned']+=1;top,email,correct=adjudicated[0]
            is_observed=top.get('status')=='observed';is_inferred=top.get('status')=='inferred'
            totals['observed']+=is_observed;totals['inferred']+=is_inferred
            totals['evidence_complete']+=bool(top.get('domain_evidence') and (top.get('evidence') or top.get('pattern_evidence_ids')))
            totals['dns_completed']+=top.get('domain_validation',{}).get('mode')=='live' and top['domain_validation']['status'] in {'MAIL_ROUTING_PRESENT','NO_MAIL_SERVICE','DOMAIN_NOT_FOUND'}
            assessment=top.get('mailbox_assessment') or {}
            totals['independent_mailbox_positive']+=bool(predictions.get('mode') not in {'fixture','contract','synthetic','source_replay'} and is_observed and top.get('mailbox_verification')=='deliverable' and assessment.get('contact_mailbox_provider') and assessment.get('contact_mailbox_checked_at') and assessment.get('contact_email_catch_all')=='no')
            if correct is not None:
                totals['evaluable_top1']+=1;totals['evaluable_returned']+=1;totals['top1_correct']+=correct
                if is_inferred:totals['inference_evaluable']+=1;totals['inference_correct']+=correct
                if is_observed:totals['published_evaluable']+=1;totals['published_correct']+=correct
            # A top-three success is known if any address matches; a negative
            # result requires every returned address to have a negative label.
            known_top3=any(j is True for _,_,j in adjudicated)
            if known_top3 or all(j is False for _,_,j in adjudicated):
                totals['top3_evaluable']+=1;totals['top3_correct']+=known_top3
            d=valid_domain(top.get('domain') or email.rsplit('@',1)[1])
            domains={v for x in r.get('independently_established_company_domains',[]) if (v:=valid_domain(x))}
            rejected_domains={v for x in r.get('independently_rejected_company_domains',[]) if (v:=valid_domain(x))}
            if domains&rejected_domains:raise ValueError('Contradictory domain labels')
            if d in domains or d in rejected_domains or (d and r.get('independently_exhaustive_company_domains') is True):
                totals['domain_evaluable']+=1;totals['domain_correct']+=d in domains
            # These assessments are independent evidence, not the engine's own confidence.
            for field,prefix in [('identity_assessments','identity'),('company_assessments','company')]:
                value=r.get(field,{}).get(email)
                if value in {'correct','incorrect'}:
                    totals[prefix+'_adjudicated']+=1;totals[prefix+'_incorrect']+=value=='incorrect'
        for _,email,j in adjudicated:
            if j is True:totals['true_positive_candidates']+=1
            elif j is False:totals['false_positive_candidates']+=1;totals['known_negative_returned']+=1
        for email in addresses(p.get('rejected_candidates',[]))-seen:
            if judgement(email) is False:totals['known_negative_rejected']+=1
        if isinstance(p.get('duration_seconds'),(int,float)) and p['duration_seconds']>=0:times.append(p['duration_seconds'])
        if isinstance(p.get('cost_cents'),(int,float)) and p['cost_cents']>=0:costs.append(p['cost_cents'])
    t=totals;n=t['targets'];e=t['evaluable_top1'];positives=t['positive_targets']
    metrics={
        'published_email_discovery_rate':ratio(t['observed'],n),'candidate_coverage':ratio(t['returned'],n),'inferred_candidate_coverage':ratio(t['inferred'],n),
        'domain_resolution_accuracy':ratio(t['domain_correct'],t['domain_evaluable']),'top1_accuracy':ratio(t['top1_correct'],e),
        'top3_accuracy':ratio(t['top3_correct'],t['top3_evaluable']),
        'candidate_precision_on_adjudicated':ratio(t['true_positive_candidates'],t['true_positive_candidates']+t['false_positive_candidates']),
        'top1_known_positive_recall':ratio(t['top1_correct'],positives),'top3_known_positive_recall':ratio(t['top3_correct'],positives),
        'false_positive_rate_on_adjudicated_candidate_universe':ratio(t['known_negative_returned'],t['known_negative_returned']+t['known_negative_rejected']) if t['known_negative_rejected'] else ratio(0,0),
        'incorrect_identity_association_rate':ratio(t['identity_incorrect'],t['identity_adjudicated']),
        'incorrect_company_association_rate':ratio(t['company_incorrect'],t['company_adjudicated']),
        'pattern_inference_accuracy':ratio(t['inference_correct'],t['inference_evaluable']),
        'published_accuracy_on_adjudicated':ratio(t['published_correct'],t['published_evaluable']),
        'evidence_completeness':ratio(t['evidence_complete'],t['returned']),'dns_validation_coverage':ratio(t['dns_completed'],t['returned']),
        'independent_verified_mailbox_rate':ratio(t['independent_mailbox_positive'],n),'unresolved_rate':ratio(n-t['returned'],n)}
    return {'cohort':predictions['cohort'],'mode':predictions.get('mode'),'counts':t,'metrics':metrics,
            'top1_accuracy_on_returned_with_truth':metrics['top1_accuracy']['rate'],
            'top1_recall_on_independent_truth':metrics['top1_known_positive_recall']['rate'],
            'top3_recall_on_independent_truth':metrics['top3_known_positive_recall']['rate'],
            'top1_ci95':wilson(t['top1_correct'],e),'unevaluable_without_current_truth':n-t['independent_truth'],
            'unevaluable_top1':t['returned']-e,'mean_duration_seconds':sum(times)/len(times) if times else None,'duration_sample_size':len(times),
            'mean_cost_cents':sum(costs)/len(costs) if costs else None,'cost_sample_size':len(costs),'unresolved':n-t['returned'],
            'limitations':['Recall uses known independently labelled positive targets; incomplete truth may miss valid alternatives.','False-positive rate requires adjudicated rejected as well as returned candidates.','No independent association labels means no association accuracy estimate.']}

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
    if a.command=='freeze':write_private(a.receipt,{'predictions_sha256':sha(a.predictions)})
    else:print(json.dumps(evaluate_frozen(a.predictions,a.receipt,a.truth),indent=2))
if __name__=='__main__':main()
