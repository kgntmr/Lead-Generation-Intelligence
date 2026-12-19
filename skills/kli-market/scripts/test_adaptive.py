import unittest
from adaptive import next_round,diagnose,METHODS,method_summary,method_bonus
from rank_email import ranked,ranked_many
from intelligence import evaluate
from test_rank_email import data,pair,target

def lead(i,**kw):
    return dict(id=str(i),person='A Person',company='Example Company',domain='example.org',
                identity='current',domain_status='confirmed',mobile='none',office='none',email='none',attempts=[])|kw
def attempt(method,outcome='no_result'):
    return dict(method=method,outcome=outcome)

class AdaptiveTests(unittest.TestCase):
    def test_baseline_fairness_and_budget(self):
        rows=[lead(1,attempts=[attempt('baseline')]),lead(2),lead(3)]
        r=next_round(rows,1)
        self.assertEqual([(a['id'],a['method']) for a in r['actions']],[('2','baseline')])
        self.assertEqual([a['id'] for a in r['pending']],['3','1'])
        self.assertEqual(len(next_round(rows,0)['actions']),0)
    def test_distinct_methods_after_failure(self):
        t=lead(1,attempts=[attempt('baseline','blocked')]);seen={'baseline'}
        for _ in range(10):
            a=next_round([t],1)['actions'][0]
            self.assertNotIn(a['method'],seen)
            self.assertTrue(a['queries'])
            seen.add(a['method']);t['attempts'].append(attempt(a['method'],'blocked'))
        self.assertGreater(len(seen),8)
        self.assertTrue(next_round([lead(1,attempts=[attempt(m) for m in METHODS])],1)['deferred'])
    def test_resolution_and_priorities(self):
        t=lead(1,identity='unresolved',domain_status='unresolved',domain='',attempts=[attempt('baseline')])
        self.assertEqual(next_round([t])['actions'][0]['method'],'identity_disambiguation')
        t.update(identity='current',email='weak')
        self.assertEqual(next_round([t])['actions'][0]['method'],'domain_legal_brand')
        t.update(email='published',domain_status='confirmed')
        self.assertEqual(next_round([t])['actions'][0]['method'],'mobile_trade')
        self.assertFalse(next_round([lead(1,suppressed=True)])['actions'])
    def test_no_generic_or_planned_coverage(self):
        t=lead(1,attempts=[attempt('baseline','planned')],company_phone='012345678')
        self.assertEqual(next_round([t])['actions'][0]['method'],'baseline')
        r=next_round([lead(2,attempts=[attempt('baseline')],email='published',mobile='published',office='published',profile_confirmed=True)])
        self.assertFalse(r['actions'])
    def test_method_yield_deduplicates_and_requires_review(self):
        hit=dict(method='email_pdf',outcome='found',source_reviewed=True,gains=['published_email','published_email'])
        bad=dict(hit,source_reviewed=False)
        r=method_summary([lead(1,attempts=[hit,hit]),lead(2,attempts=[bad]),lead(3,attempts=[attempt('email_pdf','limited')])])['email_pdf']
        self.assertEqual(r,dict(attempted=3,gains=1,blocked_or_limited=1,by_gain={'published_email':1}))
        self.assertEqual(method_bonus('email_pdf',{'email_pdf':r}),2)
        self.assertEqual(method_bonus('email_pdf',{'email_pdf':{'attempted':1,'gains':1}}),0)
    def test_diagnose(self):
        base=dict(reference_present=True,identity='current',domain_status='confirmed')
        es=[dict(base,top1_match=True),dict(base,top3_match=True,candidate_count=3),dict(base,candidate_count=1,scope='affiliate'),
            dict(base,candidate_count=2),dict(base,identity='unresolved'),dict(base,domain_status='unresolved'),base,dict(reference_present=False)]
        self.assertEqual(diagnose(es),dict(first_choice_match=1,ranking_error=1,domain_scope_error=1,wrong_shortlist=1,identity_gap=1,domain_gap=1,pattern_or_publication_gap=1,unscored_reference_missing=1))
class RankingEnhancements(unittest.TestCase):
    def test_date_and_source_strength(self):
        e=[pair('David','Jones','djones',source_type='directory',published_on='2026-07-01'),
           pair('Nina','Park','nina.park',source_type='employer',published_on='2026-01-01')]
        self.assertEqual(ranked(data(e))[0]['pattern'],'first.last')
        e[0]['source_type']='employer'
        self.assertEqual(ranked(data(e))[0]['pattern'],'flast')
    def test_mirror_doc_and_hint_family(self):
        e=[pair('David','Jones','djones',document_id='shared_doc'),pair('Nina','Park','npark',source='https://example.net/mirror',document_id='shared_doc')]
        self.assertEqual(ranked(data(e))[0]['tier'],'P0.3C')
        hints=[dict(domain='example.org',rule='firstl',kind='public_company_format',source='https://one.example.net/a',origin_family='same',reviewed=True),
               dict(domain='example.org',rule='firstl',kind='public_company_format',source='https://two.example.net/b',origin_family='same',reviewed=True),
               dict(domain='example.org',rule='first.last',kind='public_company_format',source='https://three.example.net/a',reviewed=True,format_share=70)]
        r=ranked(data(pattern_hints=hints))
        self.assertEqual(r[0]['pattern'],'first.last');self.assertEqual(r[1]['hint_source_families'],1)
    def test_mirrored_document_holdout(self):
        e=[pair('David','Jones','djones',document_id='single'),pair('Nina','Park','npark',document_id='single'),pair('Kim','Hall','khall',source='https://example.net/mirror',document_id='single')]
        r=evaluate('example.org',e)
        self.assertEqual(r['documents'],1)
        self.assertEqual(r['document'],dict(exact=0,wrong=0,abstained=3))
    def test_id_collisions_and_cross_domain_restrictions(self):
        e=[pair('David','Jones','djones')]
        a=target(target_id='a',employer_id='e')
        b=target(target_id='b',employer_id='e')
        self.assertFalse(ranked_many([data(e,[a,b])]))
        d=data(e,[a])
        other=data([], [dict(a,restricted=True)],domain='example.net',domain_scope='trading')
        self.assertFalse(ranked_many([d,other]))
    def test_global_cap_scope_and_publication(self):
        def dd(domain,scope='current_exact',**kw):
            e=[pair('David','Jones','djones'),pair('Nina','Park','nina.park'),pair('Jamie','Hart','jamie')]
            for x in e:x['email']=x['email'].split('@')[0]+'@'+domain
            return data(e,[target(target_id='t',employer_id='e')],domain=domain,domain_scope=scope,**kw)
        a,b,c=dd('example.org'),dd('example.net','trading'),dd('example.com','affiliate')
        self.assertEqual(len(ranked_many([a,b,c])),3)
        self.assertFalse(ranked(c))
        old=dd('example.com','historical_active')
        self.assertFalse(ranked(old))
        self.assertTrue(all(r['tier']=='P0.3C' for r in ranked(dict(old,current_mail_use_reviewed=True))))
        b['targets'][0]['published_email']=True
        self.assertFalse(ranked_many([a,b]))
        b['targets'][0]['published_email']=False;b['targets'][0]['employer_id']='other'
        with self.assertRaises(ValueError):ranked_many([a,b])
if __name__=='__main__':unittest.main()
