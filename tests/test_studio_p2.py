"""P2 integration: real bounded PDF parsing, synthetic sources, no external traffic."""
import base64
import hashlib
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from lead_engine import studio_web as web, studio_pdf as pdf, acquisition
from test_studio_web import approval, seed
from test_sales_workspace import headers
from test_multisource import minimal_pdf

SECRET='synthetic_private_parser_secret_12345'
URL='https://company-a.example.org/annual-report-2026.pdf'
RAW=minimal_pdf('Synthetic company-a. We employ 45 people. We use Power BI.')

def configure(monkeypatch):
    monkeypatch.setenv('KW_STUDIO_PDF_ENDPOINT','http://studio-document:8000')
    monkeypatch.setenv('KW_STUDIO_PDF_SECRET',SECRET)
    return pdf.configured()

def bridge(client):
    def send(request):
        result=client.post('/extract',headers=dict(request.headers),content=request.content)
        return httpx.Response(result.status_code,stream=httpx.ByteStream(result.content))
    return httpx.MockTransport(send)

def test_real_private_pdf_parser(monkeypatch):
    config=configure(monkeypatch)
    worker=TestClient(pdf.create_app(secret=SECRET))
    body={'pdf':base64.b64encode(RAW).decode(),'source':URL,'company':'Synthetic company-a'}
    assert worker.post('/extract',json=body).status_code==403
    facts=pdf.extract(config,RAW,URL,body['company'],transport=bridge(worker))
    assert {f['field'] for f in facts}=={'employees','erp_product'}
    assert all(f['page']=='page 1' and f['sha256']==hashlib.sha256(RAW).hexdigest() for f in facts)
    assert 'Synthetic company-a' not in json.dumps(facts)
    assert pdf.extract(config,RAW,URL,'Other employer',transport=bridge(worker))==[]
    assert worker.post('/extract',headers={'Authorization':'Bearer '+SECRET},content=b'x'*(pdf.MAX_REQUEST+1)).status_code==413

def test_parser_response_fail_closed(monkeypatch):
    config=configure(monkeypatch)
    for output in [
        [{'field':'employees','low':45,'high':45,'page':'page 1','email':'untrusted'}],
        [{'field':'employees','low':99,'high':1,'page':'page 1'}],
        [{'field':'erp_product','value':'unknown','page':'page 1'}],
        [{'field':'employees','low':45,'high':45,'page':'page 999'}],
    ]:
        with pytest.raises(ValueError):
            pdf.extract(config,RAW,URL,'Synthetic company-a',transport=httpx.MockTransport(lambda req:httpx.Response(200,stream=httpx.ByteStream(json.dumps(output).encode()))))
    monkeypatch.setenv('KW_STUDIO_PDF_ENDPOINT','https://outside.example.org')
    assert pdf.configured() is None

def test_web_pdf_review_end_to_end(app,auth,prod_store,monkeypatch):
    config=configure(monkeypatch);approval(monkeypatch);seed(prod_store)
    service=TestClient(pdf.create_app(secret=SECRET,parser=lambda raw,kind:[
        ['page 1','Synthetic company-a\nWe employ 45 people.\nWe use Power BI.\nIndividual personal details not exported.']]))
    original=pdf.extract
    monkeypatch.setattr(pdf,'extract',lambda c,raw,url,company,**kw: original(c,raw,url,company,transport=bridge(service),**kw))
    monkeypatch.setattr(web.time,'sleep',lambda delay:None)
    calls=[]
    def fetch(p,runtime,**kwargs):
        u=p['url'];calls.append(u)
        if u.endswith('/robots.txt'):return b'User-agent: *\nDisallow: /staff-report.pdf\n',{}
        if u==URL:return RAW,{}
        if u.endswith('/about'):return b'<body><p>Our annual turnover is \xe2\x82\xac6 million.</p></body>',{}
        return b'<a href="/about">About</a><a href="/annual-report-2026.pdf">Annual report</a><a href="/staff-report.pdf">Staff</a><a href="https://evil.example.org/annual-report.pdf">External</a>',{}
    monkeypatch.setattr(acquisition,'fetch',fetch)
    c=TestClient(app);h=headers(auth)
    assert c.get('/v1/sales/studio/config',headers=h).json()['web_pdf_enabled']
    r=c.post('/v1/sales/studio/runs',headers=h,json={'provider':'public_web','mode':'web','request_key':'p2-integrated','limit':1}).json()
    item=c.get('/v1/sales/studio/runs',headers=h).json()['items'][0]
    assert item['state']=='completed',item
    result=item['result'];assert result['pdf_attempts']==result['pdf_extracted']==1
    assert result['fetches']<=web.MAX_FETCHES
    company=result['companies'][0]
    assert {f['field'] for f in company['facts']}=={'employees','erp_product','revenue_eur'}
    assert not company['missing_evidence']
    assert not any('evil' in x or 'staff-report' in x or 'company-b' in x for x in calls)
    fact=next(f for f in company['facts'] if f.get('page')=='page 1')
    assert fact['review']=='pending'
    assert c.post('/v1/sales/studio/review',headers=h,json={'run_id':item['id'],'fact_id':fact['id'],'decision':'approved','expected_revision':0}).status_code==200
    detail=c.post('/v1/sales/graph/detail',headers=h,json={'id':'company-a'}).json()
    assert detail['studio_evidence'][0]['page']=='page 1'

def test_directory_list_and_multiple_exact_urls(monkeypatch):
    directory='https://directory.example.org/'
    urls=[directory+'exhibitors',directory+'directory']
    approval(monkeypatch,urls)
    monkeypatch.setattr(web.time,'sleep',lambda delay:None)
    called=[]
    raw=b'<script type="application/ld+json">{"@type":"ItemList","itemListElement":[{"@type":"ListItem","item":{"@type":"Organization","name":"Synthetic Ltd","url":"https://synthetic.example.org/"}},{"@type":"ListItem","item":{"@type":"Person","name":"Not a company","url":"https://person.example.org/"}}]}</script>'
    def fetch(p,runtime,**kwargs):
        called.append(p['url'])
        return (b'User-agent: *\nDisallow:\n' if p['url'].endswith('/robots.txt') else raw),{}
    result=web.WebRun(web.configured(),fetcher=fetch).run([],lambda row:False)
    assert all(url in called for url in urls)
    assert len(result['directory_sources'])==2
    assert len(result['discovery_candidates'])==1
    assert not any('synthetic.example.org' in url or 'person.example.org' in url for url in called)

def test_pdf_failure_keeps_html(monkeypatch):
    config=configure(monkeypatch);approval(monkeypatch)
    monkeypatch.setattr(web.time,'sleep',lambda delay:None)
    def fail(*args,**kwargs):raise httpx.ConnectError('offline')
    monkeypatch.setattr(pdf,'extract',fail)
    def fetch(p,runtime,**kwargs):
        u=p['url']
        if u.endswith('/robots.txt'):return b'User-agent: *\nDisallow:\n',{}
        if u==URL:return RAW,{}
        return b'<body><p>We employ 45 people.</p><a href="/annual-report-2026.pdf">Report</a></body>',{}
    result=web.WebRun(web.configured(),fetcher=fetch,pdf_config=config).run([{'company_id':'test','company':'Synthetic company-a','website':'https://company-a.example.org/'}],lambda row:True)
    assert result['pdf_attempts']==1 and result['pdf_extracted']==0
    assert result['companies'][0]['facts'][0]['field']=='employees'
    assert any(r['state']=='document_failed' for r in result['companies'][0]['sources'])
