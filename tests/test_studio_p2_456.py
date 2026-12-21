"""Frozen P2.4–6 integration: synthetic existing evidence, no personal collection."""
import json
from datetime import date,timedelta
from fastapi.testclient import TestClient
from lead_engine import sales_store as s,market_research_store as market,studio_p2,studio_web as web,acquisition
from test_sales_workspace import headers
from test_studio_web import seed,approval

def claim(c,ident,subject,object_id,predicate,*,kind=None,value=None,basis='observed',status='observed'):
    c.execute(market.claims.insert().values(id=ident,version=34,subject_id=subject,object_id=object_id,
        predicate=predicate,relation_kind=kind,status=status,basis=basis,directed=bool(object_id),
        source_host='company-a.example.org',payload_json=json.dumps({'value_json':json.dumps(value or {}),'locator':'https://company-a.example.org/about'})))

def test_conflicting_identity_and_existing_channel_attribution(prod_store):
    seed(prod_store)
    with prod_store.engine.begin() as c:
        for i,name in [('p1','Synthetic Same'),('p2','synthetic same'),('p3','Synthetic Unique'),('p4','Synthetic Other'),('p5','Synthetic Blocked')]:
            c.execute(market.nodes.insert().values(id=i,version=34,kind='research_person',label=name,title='',payload_json='{}'))
            claim(c,'role-'+i,i,'company-a','candidate_role',kind='research_role',value={'reported':'Finance Director'})
        claim(c,'second-role','p4','company-a','candidate_role',kind='research_role',value={'reported':'Operations Manager'})
        claim(c,'fallback','company-a',None,'office_phone',value={'reported':'synthetic fallback'})
        c.execute(s.blocks.insert().values(id='p5',kind='graph_suppression',at='2026-12-01'))
        now=date.today().isoformat()
        c.execute(s.imports.insert().values(version=34,digest='b'*64,imported_at=now,reconciled_at=now,counts_json='{}'))
        c.execute(s.accounts.insert().values(id='company-a',label='Synthetic company-a',profile_json='{}',fingerprint='c'*64,source_version=34,active=True,approved=False,updated_at=now))
        for i in ('p1','p2','p3','p4','p5','unattributed'):
            c.execute(s.contacts.insert().values(id='channel-'+i,account_id='company-a',person_id=i,name='Synthetic',title='Finance Director',channel='email',value='synthetic@example.org',evidence_json='{}',expires_on=(date.today()+timedelta(days=1)).isoformat(),fingerprint='d'*64,source_version=34,active=True,approved=False))
        ctx=studio_p2.graph_context(c,'company-a',34)
        assert ctx['conflicting_role_people']==3 and ctx['observed_role_people']==1
        assert ctx['eligible_direct_people_by_channel']=={'mobile':0,'email':1,'office':0}
        assert ctx['company_fallback_types']==['office_phone']
        assert ctx['identity_review_required'] and ctx['account_review_available']
        assert ctx['professional_evidence_action']=='review_identity_conflicts'
        assert 'synthetic@example.org' not in json.dumps(ctx)
        c.execute(s.blocks.insert().values(id='p3',kind='graph_suppression',at=now))
        assert studio_p2.graph_context(c,'company-a',34)['eligible_direct_people_by_channel']['email']==0

def test_typed_relationship_owner_review_and_suppression(app,auth,prod_store,monkeypatch):
    approval(monkeypatch);seed(prod_store)
    with prod_store.engine.begin() as c:
        claim(c,'inverse','company-c','company-a','subsidiary',kind='subsidiary')
    org={'@type':'Organization','name':'Synthetic company-a','url':'https://company-a.example.org/',
         'parentOrganization':{'@type':'Organization','name':'Synthetic company-c','url':'https://company-c.example.org/'},
         'subOrganization':[{'@type':'Organization','name':'Synthetic '+x,'url':'https://'+x+'.example.org/'} for x in ('company-b','unknown')]+[{'@type':'Person','name':'Ignored','url':'https://person.example.org/'}]}
    raw=('<script type="application/ld+json">'+json.dumps(org)+'</script>').encode()
    calls=[]
    def fetch(p,runtime,**kwargs):
        calls.append(p['url'])
        return (b'User-agent: *\nDisallow:' if p['url'].endswith('/robots.txt') else raw),{}
    monkeypatch.setattr(acquisition,'fetch',fetch)
    monkeypatch.setattr(web.time,'sleep',lambda delay:None)
    client=TestClient(app);h=headers(auth)
    r=client.post('/v1/sales/studio/runs',headers=h,json={'provider':'public_web','mode':'web','request_key':'relationship-test','limit':1})
    assert r.status_code==200,r.text
    item=client.get('/v1/sales/studio/runs',headers=h).json()['items'][0]
    assert item['state']=='completed',item
    company=item['result']['companies'][0]
    assert company['company_id']=='company-a'
    assert company['unresolved_relationships']==2
    assert len(company['facts'])==1
    fact=company['facts'][0]
    assert fact['relationship']=='parent_company' and fact['counterparty_id']=='company-c'
    assert fact['existing_relationship'] and fact['period']=='unknown'
    assert all('company-a.example.org' in url for url in calls)
    assert 'company-b' not in json.dumps(item) and 'Ignored' not in json.dumps(item)
    payload={'run_id':item['id'],'fact_id':fact['id'],'decision':'approved','expected_revision':0}
    assert client.post('/v1/sales/studio/review',headers=h,json=payload).status_code==200
    detail=client.post('/v1/sales/graph/detail',headers=h,json={'id':'company-a'}).json()
    assert detail['studio_evidence'][0]['counterparty_id']=='company-c'
    with prod_store.engine.begin() as c:c.execute(s.blocks.insert().values(id='company-c',kind='graph_suppression',at='2026-12-01'))
    assert client.post('/v1/sales/studio/review',headers=h,json=payload|{'expected_revision':1}).status_code==404
    assert not client.get('/v1/sales/studio/runs',headers=h).json()['items'][0]['result']['companies'][0]['facts']
    assert not client.post('/v1/sales/graph/detail',headers=h,json={'id':'company-a'}).json()['studio_evidence']
