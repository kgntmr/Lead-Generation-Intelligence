import json,sqlite3,unittest
from metrics import inventory

class Metrics(unittest.TestCase):
    def test_inventory_deduplicates_distinct_people_and_excludes_affiliates_and_suppression(self):
        c=sqlite3.connect(':memory:')
        c.executescript('create table entities(id,kind);create table suppressions(entity_id);create table claims(subject_id,object_id,predicate,value_json,status);')
        c.executemany('insert into entities values(?,?)',[('a','research_person'),('b','research_person'),('d','research_person'),('c','research_company'),('x','research_company')])
        c.execute('insert into suppressions values(?)',('d',))
        c.execute('insert into suppressions values(?)',('x',))
        def add(sub,obj,pred,reported,basis='observed',status='pending'):
            c.execute('insert into claims values(?,?,?,?,?)',(sub,obj,pred,json.dumps(dict(reported=reported,basis=basis)),status))
        add('a','c','reported_work_email','A@example.org')
        add('a','c','reported_work_email','a@example.org',basis='historical')
        add('a','c','predicted_work_email',{'address':'ax@example.org'},'predicted','inferred')
        add('a','c','predicted_work_email','a.x@example.org','predicted','inferred')
        add('b','c','affiliate_work_email','b@affiliate.org')
        add('b','c','affiliate_email_hypothesis',{'address':'bb@affiliate.org'},'predicted','inferred')
        add('d','c','reported_work_email','d@example.org')
        add('b','x','reported_work_email','b@example.org')
        add('b','c','reported_work_email','not-an-address')
        add('a','c','listed_mobile','+353 87 111 1111')
        add('a','c','listed_mobile','+353871111111')
        add('c',None,'listed_mobile','+353871111111')
        add('b','c','reported_work_email','b@example.org', status='rejected')
        result=inventory(c)
        self.assertEqual((result['companies'],result['people'],result['email_union_people']),(1,2,1))
        self.assertEqual(result['channels']['published_email'],dict(people=1,distinct_values=1,person_company_value_links=1,explicit_historical_people=1))
        self.assertEqual(result['channels']['predicted_email']['people'],1)
        self.assertEqual(result['channels']['predicted_email']['distinct_values'],2)
        self.assertEqual(result['channels']['affiliate_published_email']['people'],1)
        self.assertEqual(result['channels']['listed_mobile']['distinct_values'],1)
        c.close()

if __name__=='__main__':unittest.main()
