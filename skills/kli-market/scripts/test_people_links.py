"""Synthetic person-link regression fixtures; no real contact data."""
import unittest,sqlite3,json
from people_links import validate,same_evidence,inventory,visible,queries

class Links(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.c.executescript("""
        create table entities(id text,kind text,label text);
        create table suppressions(entity_id text);
        create table claims(subject_id text,object_id text,predicate text,value_json text,locator text,status text);
        insert into entities values('a','research_person','A Person'),('b','research_person','B Person'),('c','research_person','C Person'),('x','research_company','X Firm'),('y','research_company','Y Firm');
        """)
        self.v=dict(reported=dict(context_company_ids=['x'],context_key='board',evidence_kind='director_register',summary='Both listed as directors.',source_reviewed=True),basis='historical',as_of='2025')
        self.url='https://example.org/board'
    def resolve(self,x):
        row=self.c.execute('select kind from entities where id=? and id not in (select entity_id from suppressions)',(x,)).fetchone()
        if not row:raise ValueError('Unknown or suppressed')
        return x,row[0]
    def store(self,p='co_director_with',v=None,a='a',b='b',url=None):
        v=dict(v or self.v)
        a,b,v['reported']=validate(a,b,p,v,self.resolve)
        self.c.execute('insert into claims values(?,?,?,?,?,?)',(a,b,p,json.dumps(v),url or self.url,'pending'))
        return a,b,v
    def test_symmetric_dedupe(self):
        a,b,v=self.store(a='b',b='a')
        self.assertEqual((a,b),('a','b'))
        self.assertTrue(same_evidence(self.c,'b','a','co_director_with',dict(v,checked='2026-01-03'),self.url))
        self.assertFalse(same_evidence(self.c,'a','b','co_director_with',dict(v,as_of='2026'),self.url))
        self.store(url='https://example.net/register')
        r=inventory(self.c)
        self.assertEqual((r['distinct_pairs'],r['evidence_rows'],r['typed_edges']),(1,2,1))
        self.assertEqual(r['by_type'],{'co_director_with':1})
    def test_reject(self):
        for v in [dict(self.v,basis='predicted'),dict(self.v,reported=dict(self.v['reported'],source_reviewed=False)),dict(self.v,reported=dict(self.v['reported'],context_company_ids=['c'])),dict(self.v,reported=dict(self.v['reported'],evidence_kind='named_leadership_listing'))]:
            with self.assertRaises(ValueError):validate('a','b','co_director_with',v,self.resolve)
        with self.assertRaises(ValueError):validate('a','a','co_director_with',self.v,self.resolve)
        with self.assertRaises(ValueError):validate('a','b','friends_with',self.v,self.resolve)
        with self.assertRaises(ValueError):validate('a','b','transaction_counterpart_with',dict(self.v,reported=dict(self.v['reported'],evidence_kind='named_transaction_roles')),self.resolve)
    def test_context_and_suppression(self):
        _,_,v=self.store()
        self.store('co_listed_leadership_with',dict(self.v,reported=dict(self.v['reported'],evidence_kind='named_leadership_listing',context_key='team')),a='a',b='c')
        r=inventory(self.c,['A Person'],True)
        self.assertEqual((r['documented_pairs'],r['shared_context_pairs'],r['people_linked']),(1,1,3))
        self.assertEqual(inventory(self.c,['B Person'])['distinct_pairs'],1)
        self.c.execute("insert into suppressions values('b')")
        self.assertEqual(inventory(self.c)['distinct_pairs'],1)
        self.c.execute("insert into suppressions values('x')")
        self.assertFalse(visible(self.c,v))
        self.assertEqual(inventory(self.c)['distinct_pairs'],0)
        with self.assertRaises(ValueError):validate('a','c','co_director_with',self.v,self.resolve)
    def test_direction_and_conflict(self):
        v=dict(self.v,reported=dict(self.v['reported'],evidence_kind='explicit_reporting_line',context_key='reporting'))
        a,b,v=self.store('reports_to',v,a='b',b='a')
        self.assertEqual((a,b),('b','a'))
        self.assertFalse(same_evidence(self.c,'a','b','reports_to',v,self.url))
        self.store('co_director_with',dict(self.v,basis='conflicting'),a='b',b='c')
        r=inventory(self.c)
        self.assertEqual((r['distinct_pairs'],r['historical_pairs'],r['conflicting_rows']),(1,1,1))
    def test_legacy_and_queries(self):
        self.c.execute("insert into claims values('a','b','co_founded_with','{}','https://example.org','pending')")
        self.assertEqual(inventory(self.c)['legacy_only_pairs'],1)
        self.store('co_founded_with',dict(self.v,reported=dict(self.v['reported'],evidence_kind='founding_statement',context_key='founding')))
        self.assertEqual((inventory(self.c)['legacy_only_pairs'],inventory(self.c)['distinct_pairs']),(0,1))
        self.assertEqual(len(queries('A Person','X Firm','B Person')),5)
if __name__=='__main__':unittest.main()
