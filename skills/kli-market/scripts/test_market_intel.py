"""Synthetic graph fixtures for market intelligence. No live data or network access."""
import datetime as dt
import json
import sqlite3
import unittest
import tempfile, subprocess, sys, zipfile
from pathlib import Path
import market
import market_intel as mi
import segments

ON='2026-01-10'
URL='https://example.org/directory/a'

class MarketIntelligenceTest(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.c.executescript("""
        create table entities(id text,kind text,label text);
        create table suppressions(entity_id text);
        create table claims(subject_id text,object_id text,predicate text,value_json text,locator text,status text);
        insert into entities values ('a','research_company','Alpha'),('b','research_company','Beta'),
          ('c','research_company','Gamma'),('z','research_company','Excluded'),('p','research_person','Demo Person');
        """)
        segments.schema(self.c)
        segments.update(self.c,{'profiles':[dict(name='Demo',state='active',industries=['Wholesale'],roles=['finance director'],employees=[20,100],revenue_eur=[5000000,None])],
            'segments':[dict(company=k,industries=['Wholesale'],subindustry='Tools',checked=ON,sources=[URL],employees=[20,30],revenue_eur=[5000000,6000000]) for k in ('a','b','c')] +
            [dict(company='z',industries=['Wholesale'],subindustry='Tools',checked=ON,sources=[URL],employees=[500,600])]})
        self.base=dict(checked=ON,review_due='2026-02-10',as_of=ON,basis='observed')
    def tearDown(self):
        self.c.close()
    def row(self,sub,obj,pred,r,basis='observed',url=URL,status='pending',**kw):
        v=dict(self.base,reported=r,basis=basis)|kw
        self.c.execute('insert into claims values(?,?,?,?,?,?)',(sub,obj,pred,json.dumps(v),url,status))
        return v
    def validate(self,field,kind='research_company',other=None,basis='observed',**r):
        return mi.validate(field,kind,other,dict(self.base,basis=basis,reported=dict(summary='Evidence',source_reviewed=True)|r),URL,None)
    def test_source_registry_measured_and_deduped(self):
        r=self.validate('market_source_review',other='research_person',source_root='https://example.org/directory',
           family='trade_directory',outcome='found',method='mobile_trade',attempt_id='run-a',seconds=30,queries=2,sectors=['Tools'],next_step='next entry')
        self.row('a','p','market_source_review',r)
        self.row('a','p','market_source_review',r)
        self.row('p','a','listed_mobile','+12025550123')
        x=mi.source_registry(self.c,ON)['sources'][0]
        self.assertEqual((x['attempts'],x['seconds'],x['queries'],x['distinct_targets']),(1,30,2,1))
        self.assertEqual(x['observed_channel_people'],{'named_mobile':1})
        self.c.execute("insert into suppressions values ('p')")
        self.assertFalse(mi.source_registry(self.c,ON)['sources'])
    def test_invalid_source_root_and_negative_effort(self):
        r=dict(source_root='https://example.net/directory',family='trade_directory',outcome='found',method='mobile_trade',attempt_id='run-a',seconds=30,queries=2,sectors=['Tools'],next_step='')
        with self.assertRaises(ValueError):self.validate('market_source_review',**r)
        r.update(source_root='https://example.org/directory',seconds=-1)
        with self.assertRaises(ValueError):self.validate('market_source_review',**r)
    def test_scope_and_expiry(self):
        r=self.validate('market_trigger',type='leadership_change',event_date='2026-01-01',expires_on='2026-01-12',strength='medium',relevance='Relevant finance leadership',interpretation='Potential reporting change')
        self.row('a',None,'market_trigger',r)
        old=dict(r,event_date='2025-01-01',expires_on='2025-03-01')
        self.row('a',None,'market_trigger',old)
        self.row('p','a','candidate_role','Finance Director',title='Finance Director')
        self.row('p','a','listed_mobile','+12025550123')
        self.row('p','a','reported_work_email','demo@example.org',basis='historical')
        x=mi.report(self.c,ON,'Demo')
        a=next(v for v in x['research_queue'] if v['company_id']=='a')
        self.assertEqual(len(a['active_triggers']),1)
        self.assertEqual(a['observed_channel_people']['named_mobile'],1)
        self.assertIn('published_email',a['gaps'])
        self.assertNotIn('z',[v['company_id'] for v in x['research_queue']])
        self.assertEqual(x['companies'],4)
        self.assertNotIn('+12025550123',json.dumps(x))
        self.assertNotIn('demo@example.org',json.dumps(x))
    def test_buyer_requires_inference(self):
        r=dict(profile='Demo',role='economic_buyer',basis_role='Finance Director',confidence='medium',gap='Authority unknown')
        with self.assertRaises(ValueError):self.validate('buyer_role_hypothesis',kind='research_person',other='research_company',**r)
        self.validate('buyer_role_hypothesis',kind='research_person',other='research_company',basis='inferred',**r)
    def test_axes_unknown_retained(self):
        axes={x:dict(earned=0,known=0,evidence=[],reason='Unknown') for x in mi.AXES}
        self.validate('market_fit_assessment',basis='inferred',profile='Demo',axes=axes,next_step='Research')
        axes['profile_fit']['earned']=100
        with self.assertRaises(ValueError):self.validate('market_fit_assessment',basis='inferred',profile='Demo',axes=axes,next_step='Research')
    def test_lookalikes_and_paths(self):
        r=self.validate('technology_intelligence',category='erp',product='ExampleERP',state='current_use',scope='exact employer')
        self.row('a',None,'technology_intelligence',r)
        self.row('b',None,'technology_intelligence',r)
        res=mi.lookalikes(self.c,ON,'Demo','a')
        self.assertEqual([x['company_id'] for x in res['known_candidates']],['b','c'])
        self.assertIn('technology:exampleerp',res['known_candidates'][0]['matching_dimensions'])
        link=self.validate('market_company_link',other='research_company',type='supplier',scope='documented supply')
        self.row('a','b','market_company_link',link)
        self.row('b','c','market_company_link',link)
        self.row('a','z','market_company_link',link,basis='conflicting')
        self.assertEqual([len(x['edges']) for x in mi.paths(self.c,ON,'a')['paths']],[1,2])
        self.c.execute("insert into suppressions values ('b')")
        self.assertEqual(mi.paths(self.c,ON,'a')['paths'],[])
    def test_old_graph_no_new_claims(self):
        self.assertEqual(mi.source_registry(self.c,ON)['sources'],[])
        self.assertEqual(mi.report(self.c,ON,'Demo')['companies'],4)

class ArchiveIntegration(unittest.TestCase):
    def test_append_roundtrip_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp); db=d/'base.sqlite'; c=sqlite3.connect(db)
            c.executescript("""
            pragma application_id=1263290673;
            create table entities(id text primary key,kind text,label text,native_id text,name_key text);
            create table suppressions(entity_id text);
            create table sources(id text primary key,publisher text,url text,approved_local int,origin_family text);
            create table snapshots(id text primary key,source_id text,sha256 text,retrieved_at text,record_count int);
            create table claims(id text primary key,subject_id text,predicate text,object_id text,value_json text,snapshot_id text,locator text,origin_family text,observed_at text,status text,origin_status text);
            """)
            c.execute('pragma application_id=0x4B4C4931')
            c.commit();c.close()
            base=d/'base.zip'; data=db.read_bytes()
            with zipfile.ZipFile(base,'w') as z:
                z.writestr('market.sqlite',data);z.writestr('SHA256',market.sha(data));z.writestr('runs.json','[]')
            batch=d/'batch.json'; out=d/'out.zip'; replay=d/'replay.zip'
            f=dict(subject='@c',field='market_trigger',reported=dict(summary='Published expansion',source_reviewed=True,type='expansion',event_date=ON,expires_on='2026-03-01',strength='medium',relevance='Reporting complexity',interpretation='Potential reporting opportunity'),url=URL,as_of=ON,checked=ON,basis='observed')
            batch.write_text(json.dumps(dict(date=ON,lesson={'result':'synthetic'},entities=[dict(ref='@c',kind='research_company',name='Example Tools',domain='example.org')],facts=[f])))
            def cli(*args):
                return subprocess.check_output([sys.executable,str(Path(market.__file__)),*map(str,args)],text=True)
            a=cli('append',base,batch,out); b=cli('append',out,batch,replay)
            self.assertEqual(json.loads(a.splitlines()[-1]),json.loads(b.splitlines()[-1]))
            self.assertEqual(json.loads(cli('market-sources',out,ON).splitlines()[-1])['sources'],[])
            self.assertIn('market_trigger',cli('read',out,'Example Tools'))
            with zipfile.ZipFile(replay) as z:self.assertEqual(len(json.loads(z.read('runs.json'))),1)

if __name__=='__main__':unittest.main()
