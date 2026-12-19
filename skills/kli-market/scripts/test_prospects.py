import json,sqlite3,unittest
import prospects

class ProspectsTest(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.c.executescript('''create table entities(id,kind,label);
            create table claims(subject_id,object_id,predicate,value_json,observed_at);
            create table suppressions(entity_id);''')
        for ident in ('a','b','c','d','e','f'):
            self.c.execute("insert into entities values(?,'research_company',?)",(ident,ident))
        self.seed('a','s1',None,'unresolved','Irish target')
        self.seed('b','s2','p','linked','Irish target')
        self.seed('c','s3',None,'linked','UK target; outside scope')
        self.seed('d','s4',None,'probable','Irish target')
        self.c.execute("insert into suppressions values('p')")
        self.c.execute("insert into claims values('e',null,'website','{}','2026-01-03')")
    def tearDown(self):
        self.c.close()
    def seed(self,company,sid,person,resolution,scope,date='2026-01-01'):
        self.c.execute('insert into claims values(?,?,?,?,?)',(company,person,'prospect_seed',
            json.dumps({'reported':{'seed_id':sid,'input_name':'Synthetic','resolution':resolution,'scope':scope,'next_step':'review'}}),date))
    def test_inventory_rotation_and_scope(self):
        result=prospects.select(self.c,'2026-01-04',2)
        self.assertEqual(result['seed_count'],3)
        self.assertEqual(result['unresolved_seeds'],1)
        self.assertEqual({v['company_id'] for v in result['seed_rotation']},{'a','d'})
        self.assertEqual([v['company_id'] for v in result['other_rotation']],['f','e'])
        self.assertNotIn('b',{v['company_id'] for v in result['seeds']})
    def test_stale_first_and_latest_update(self):
        self.seed('a','s1','a-person','linked','Irish target','2026-01-05')
        result=prospects.select(self.c,'2026-01-06',1)
        self.assertEqual(result['seed_count'],3)
        self.assertEqual(result['unresolved_seeds'],0)
        self.assertEqual(result['seed_rotation'][0]['company_id'],'d')
    def test_suppressed_link_never_resurfaces(self):
        self.seed('b','s2',None,'unresolved','Irish target','2026-01-05')
        result=prospects.select(self.c,'2026-01-06',5)
        self.assertNotIn('b',{v['company_id'] for v in result['seeds']+result['other_rotation']})
    def test_invalid_limit(self):
        with self.assertRaises(ValueError):prospects.select(self.c,'2026-01-06',0)

if __name__=='__main__':unittest.main()
