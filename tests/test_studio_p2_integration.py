"""Remaining frozen P2 integration: no contact collection or live services."""
import json
from fastapi.testclient import TestClient
from lead_engine import studio_p2 as p2, studio_web as web, acquisition, sales_studio, sales_store as s, market_research_store as market
from test_studio_web import approval, seed
from test_sales_workspace import headers

PUBLISHER='https://publisher.example.org/industry'
RAW=b'''<script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2023-02-01","about":[{"@type":"Organization","name":"Synthetic company-a","url":"https://company-a.example.org/","numberOfEmployees":49},{"@type":"Organization","name":"New Synthetic Engineering","url":"https://new.example.org/","numberOfEmployees":30},{"@type":"Person","name":"Do not retain","email":"private@example.org"}],"author":{"@type":"Person","name":"Author"}}</script>'''

def test_dated_company_publication():
    candidates=p2.publications(RAW,PUBLISHER)
    assert len(candidates)==2
    fact=candidates[0]['context_facts'][0]
    assert fact['published']=='2023-02-01' and fact['period']=='unknown' and fact['historical_context']
    assert 'private@example.org' not in json.dumps(candidates)
    assert p2.publications(RAW.replace(b'2023-02-01',b'2999-02-01'),PUBLISHER)==[]

def test_adaptive_priority():
    rows=[{'website':'https://first.example.org/','existing':{'employees':[],'revenue_eur':[]}},
          {'website':'https://second.example.org/','existing':{'employees':[45,45],'revenue_eur':[5000000,5000000]}},
          {'website':'https://third.example.org/','existing':{'employees':[],'revenue_eur':[]}}]
    assert p2.prioritize(rows,{'first.example.org'},2)==[rows[2],rows[1]]
    urls=['a','b','c']
    history=[{'directory_sources':[{'source':'a','candidates':1,'fetches':4},{'source':'b','candidates':2,'fetches':2}]}]
    assert p2.source_order(urls,history)==['c','b','a']

def test_publisher_context_review_does_not_fill_current_bounds(app,auth,prod_store,monkeypatch):
    approval(monkeypatch,[PUBLISHER]);seed(prod_store)
    monkeypatch.setattr(web.time,'sleep',lambda delay:None)
    def fetch(p,runtime,**kwargs):
        u=p['url']
        if u.endswith('/robots.txt'):return b'User-agent: *\nDisallow:\n',{}
        if u==PUBLISHER:return RAW,{}
        return b'<body><p>Company information.</p></body>',{}
    monkeypatch.setattr(acquisition,'fetch',fetch)
    c=TestClient(app);h=headers(auth)
    c.post('/v1/sales/studio/runs',headers=h,json={'provider':'public_web','mode':'web','request_key':'p2-publication-1','limit':1})
    item=c.get('/v1/sales/studio/runs',headers=h).json()['items'][0]
    assert item['state']=='completed',item
    result=item['result'];company=result['companies'][0]
    fact=company['facts'][0]
    assert fact['historical_context'] and fact['review']=='pending'
    assert company['graph_context']['new_contact_discovery'] is False
    assert result['discovery_candidates'][0]['company']=='New Synthetic Engineering'
    assert len(result['discovery_candidates'])==1
    assert 'private@example.org' not in json.dumps(result)
    assert c.post('/v1/sales/studio/review',headers=h,json={'run_id':item['id'],'fact_id':fact['id'],'decision':'approved','expected_revision':0}).status_code==200
    with s.transaction(prod_store,{'sub':'operator','roles':['owner']}) as conn:
        row={'employees_low':None,'employees_high':None,'revenue_low':None,'revenue_high':None}
        sales_studio.apply_missing(conn,{'sub':'operator','roles':['owner']},row,'company-a',34)
        assert row['employees_low'] is None
