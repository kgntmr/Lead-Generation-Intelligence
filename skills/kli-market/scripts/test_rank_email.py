import unittest
from rank_email import ranked
from direct import propose
from intelligence import evaluate

DOMAIN='example.org'
def pair(first,last,local,era='current',source='https://example.org/team',**kw):
    return dict(first=first,last=last,email=local+'@'+DOMAIN,source=source,reviewed=True,era=era,**kw)
def target(first='Rita',last='Field',**kw):
    return dict(first=first,last=last,role_source='https://example.org/team',reviewed=True,
                full_name_reviewed=True,identity_status='current')|kw
def data(examples=(),targets=None,**kw):
    return dict(domain=DOMAIN,domain_reviewed=True,domain_source='https://example.org/contact',
                mx_result='MX present',examples=list(examples),targets=[target()] if targets is None else targets)|kw

class RankTests(unittest.TestCase):
    def test_strong_with_current_pairs(self):
        e=[pair('David','Jones','djones'),pair('Nina','Park','npark',source='https://example.org/other')]
        r=ranked(data(e))
        self.assertEqual([(v['address'],v['tier'],v['rank']) for v in r],[('rfield@example.org','P0.3B',1)])
        self.assertEqual(r[0]['status'],'PREDICTED - NOT VERIFIED')
    def test_single_historical_undated_and_public_hint(self):
        for era in ('current','historical','undated'):
            r=ranked(data([pair('David','Jones','david.jones',era)]))
            self.assertEqual([(v['address'],v['tier']) for v in r],[('rita.field@example.org','P0.3C')])
        hint=dict(domain=DOMAIN,rule='firstl',kind='public_company_format',source='https://directory.example.net/company',reviewed=True)
        self.assertEqual(ranked(data(pattern_hints=[hint]))[0]['address'],'ritaf@example.org')
        self.assertFalse(ranked(data(pattern_hints=[dict(hint,domain='different.org')])))
        self.assertFalse(ranked(data(pattern_hints=[dict(hint,reviewed=False)])))
    def test_mixed_formats_retained_and_weak(self):
        e=[pair('David','Jones','djones'),pair('Nina','Park','npark'),pair('Jamie','Hart','jamie.hart')]
        r=ranked(data(e))
        self.assertEqual([v['address'] for v in r],['rfield@example.org','rita.field@example.org'])
        self.assertTrue(all(v['tier']=='P0.3C' for v in r))
        self.assertFalse(propose(data(e))) # strict diagnostic unchanged
    def test_no_evidence_no_candidates(self):
        self.assertFalse(ranked(data()))
        self.assertFalse(ranked(data([pair('David','Jones','djones',restricted=True)])))
        self.assertFalse(ranked(data([pair('David','Jones','djones',predicted=True)])))
    def test_identity_domain_occupied_guards(self):
        e=[pair('David','Jones','djones')]
        for t in (target(full_name_reviewed=False),target(suppressed=True),target(ambiguous=True),target(identity_status='former'),target(published_email=True),target(last='F')):
            self.assertFalse(ranked(data(e,[t])))
        self.assertFalse(ranked(data(e,domain_reviewed=False)))
        for dns in ('NXDOMAIN','null MX'):
            self.assertFalse(ranked(data(e,mx_result=dns)))
        self.assertFalse(ranked(data(e,occupied=['rfield@example.org'])))
        self.assertEqual(ranked(data(e,[target(identity_status='probable')],mx_result='unresolved'))[0]['tier'],'P0.3C')
    def test_cap_collision_and_compounds(self):
        e=[pair('David','Jones','djones'),pair('Nina','Park','nina.park'),pair('Jamie','Hart','jamie'),pair('Paul','Tom','pault')]
        self.assertEqual(len(ranked(data(e,[target(),target()]))),3)
        r=ranked(data([e[0]],[target('Rita','Field'),target('Robert','Field')]))
        self.assertFalse(r)
        self.assertFalse(ranked(data([e[0]],[target('Rita-Mae','Field')])))
    def test_no_target_leak(self):
        e=[pair('Rita','Field','rfield','historical'),pair('David','Jones','djones')]
        self.assertFalse(ranked(data(e)))
        r=ranked(data(e+[pair('Nina','Park','nina.park')]))
        self.assertEqual([v['address'] for v in r],['rita.field@example.org'])
    def test_ineligible_pairs_excluded_from_holdouts_and_reserved(self):
        e=[pair('David','Jones','djones'),pair('Nina','Park','npark'),pair('Kim','Hall','khall')]
        for flag in ('restricted','wrong_employer','placeholder','shared'):
            bad=pair('Rita','Field','rfield',**{flag:True})
            self.assertEqual(evaluate(DOMAIN,e+[bad])['people'],3)
            self.assertFalse(ranked(data(e+[bad])))
    def test_old_formats_do_not_inflate_current(self):
        e=[pair('David','Jones','djones'),pair('Nina','Park','npark','historical'),pair('Mina','Shaw','mshaw','historical')]
        r=ranked(data(e))
        self.assertEqual((r[0]['tier'],r[0]['current_people'],r[0]['historical_people']),('P0.3C',1,2))
if __name__=='__main__':unittest.main()
