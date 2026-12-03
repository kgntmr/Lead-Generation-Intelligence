from lead_engine.email_evaluation import evaluate

def test_inference_coverage_not_verified_or_truth():
    p={'cohort':'synthetic','mode':'contract','items':[{'id':'one','ranked_candidates':[{'email':'alice@example.org','status':'inferred','mailbox_verification':'NOT_CHECKED','pattern_evidence_ids':['id'],'domain_evidence':['id']}]},{'id':'two','ranked_candidates':[]}]}
    labels={'cohort':'synthetic','items':[{'id':'one','independently_established_current_emails':[]},{'id':'two','independently_established_current_emails':[]}]}
    r=evaluate(p,labels)
    assert r['counts']['returned']==1 and r['counts']['inferred']==1
    assert r['counts']['independent_mailbox_positive']==0
    assert r['top1_accuracy_on_returned_with_truth'] is None
    assert r['unevaluable_without_current_truth']==2
