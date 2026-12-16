from datetime import timedelta
import json

import httpx
import pytest
from sqlalchemy import select

from lead_engine.company_identity import identity_observations
from lead_engine.contact_documents import linked_biographies
from lead_engine.contact_pages import extract_domain_observations
from lead_engine.contact_queue import register,run_request,tasks
from lead_engine.discovery_scope import crawl
from lead_engine.document_evidence import documents,prune
from lead_engine.demand import requests
from lead_engine.find_contacts import find
from lead_engine.production_store import jobs,utcnow,source_policies
from lead_engine.profile_recovery import profiles,recover
from lead_engine.public_locators import discover,SOURCES
from lead_engine.research_plan import search_plan
from lead_engine.research_review import current_aliases
from lead_engine.role_index import encode,remembered
from test_contact_v05 import fixture
from test_multisource import approval,ROBOTS,SEED,TEAM

COMPANY='Synthetic Industrial Foods Ltd'
URL='https://example.org/team'
SCOPE=dict(publisher_kind='first_party',paths=['/team'],max_documents=3)


def test_persistent_role_terms_and_ownership(prod_store,seeded,monkeypatch):
    monkeypatch.setenv('KW_ROLE_INDEX','1')
    s=prod_store
    company,ident,old,body=fixture(s,seeded)
    register(s,approval(company,'synthetic-prof-page',URL,dict(SCOPE,max_documents=5),2))
    pages={URL:SEED,URL+'/directors':TEAM,'https://example.org/robots.txt':ROBOTS}
    r=run_request(s,ident,fetcher=lambda p,_:(pages[p['url']],{}))
    assert r['documents_researched']==2
    with s.engine.begin() as c:
        job=c.execute(select(jobs).join(tasks,tasks.c.job_id==jobs.c.id)
                      .where(tasks.c.request_id==ident)).mappings().one()
        def prior():
            return remembered(c,job,company,'contract_fixture',['finance.cfo'])
        assert prior()[0]==URL+'/directors'
        assert remembered(c,job,company,'live',['finance.cfo'])==[]
        assert remembered(c,job,seeded['b'],'contract_fixture',['finance.cfo'])==[]
        other=dict(c.execute(select(requests).where(requests.c.id==ident)).mappings().one())
        c.execute(requests.insert().values(**dict(other,id='other',actor='different')))
        c.execute(documents.update().values(request_id='other'))
        assert not prior()
        c.execute(documents.update().values(request_id=ident))
        c.execute(source_policies.update().values(enabled=False))
        assert not prior()
        c.execute(source_policies.update().values(enabled=True))
        assert prior()
        c.execute(documents.update().values(expires_at=utcnow()-timedelta(days=1)))
        assert not prior() and prune(c)==2


def test_priority_never_adds_or_unblocks_a_link():
    assert encode('<h1>CFO</h1><p hidden>CEO</p>Alex One alex@example.org')=='financecfo '*2+'financecfo'
    seed=SEED+b'<a href="/team/about">About</a>'
    pages={URL:seed,URL+'/directors':TEAM,'https://example.org/robots.txt':ROBOTS}
    order=[URL+'/invented',URL+'/confidential',URL+'/directors']
    docs,errors=crawl(URL,SCOPE,lambda u:(pages[u],{}),preferred=order)
    assert [u for u,_ in docs]==[URL,URL+'/directors'] and errors==1


def test_reviewed_trading_notice_and_alias_queries(prod_store,seeded):
    raw=b'<p>Fresh Example is a trading name of Synthetic Industrial Foods Ltd. CRO number: 900001</p>'
    assert not identity_observations(raw,COMPANY,'900002')
    assert not identity_observations(raw.replace(b'Fresh',b'Formerly Fresh'),COMPANY,'900001')
    _,val,loc=identity_observations(raw,COMPANY,'900001')[0]
    with prod_store.engine.begin() as c:
        prod_store.claim(c,seeded['a'],'website_domain','example.org',seeded['snap'],'site',status='accepted')
        prod_store.claim(c,seeded['a'],'company_identity_observation',val,seeded['snap'],loc,status='accepted')
    reviewed=current_aliases(prod_store,seeded['a'],COMPANY,'example.org')
    assert reviewed==('Fresh Example',)
    with pytest.raises(PermissionError):
        current_aliases(prod_store,seeded['a'],COMPANY,'different.org')
    control=search_plan(COMPANY,'example.org')
    trial=search_plan(COMPANY,'example.org',reviewed=reviewed)
    assert len(trial)==len(control)==5 and sum(a!=b for a,b in zip(control,trial))==1
    row=dict(url='https://linkedin.com/in/alex-example',title='Alex Example - CFO at Fresh Example',
             excerpt='Position: Fresh Example CFO 2021-01-01')
    assert not profiles([row],COMPANY)
    assert profiles([row],COMPANY,reviewed=reviewed)[0]['name']=='Alex Example'


def test_alternate_mail_is_a_proposal():
    raw=b'<address>Synthetic Industrial Foods Ltd | Email: info@other.org</address>'
    assert extract_domain_observations(raw,COMPANY)[0][1]=='other.org'
    for bad in (raw.replace(b'info',b'alex'),raw.replace(b'other.org',b'gmail.com'),
                raw.replace(b'Email',b'Agency Email'),raw.replace(b'<address>',b'<address hidden>')):
        assert not extract_domain_observations(bad,COMPANY)


BIO='''<h1>Our leadership</h1><article><h3>Alex Example</h3><span>CFO</span>
    <p>Alex joined in 2019.</p>alex.example@example.org
    <a href="https://linkedin.com/in/alex-example-888">Profile</a></article>'''


def test_biography_rejects_unrelated_people_and_ambiguous_channels():
    def parse(html):
        return linked_biographies(html.encode(),'example.org',['finance.cfo'])
    assert parse(BIO)[0]['email']=='alex.example@example.org'
    assert not parse(BIO.replace('alex-example-888','alice-example'))
    assert not parse(BIO.replace('CFO','Former CFO'))
    assert not parse(BIO.replace('<article>','<h2>Former employees</h2><article>'))
    assert not parse(BIO.replace('<article>','<h2>Our clients</h2><article>'))
    assert not parse(BIO.replace('Our leadership','Conference speakers'))
    assert not parse(BIO.replace('</article>','<a href="https://linkedin.com/in/other">Other</a></article>'))
    assert not parse(BIO.replace('alex.example@','other@'))[0]['email']


def test_review_and_conflict_holdback():
    pytest.importorskip('rapidfuzz')
    result=find(COMPANY,'example.org',[dict(url=URL,html=BIO)],enhanced=True)
    assert result['rows'][0]['publisher_count']==1
    assert result['rows'][0]['contact_email_address']=='alex.example@example.org'
    from lead_engine.research_review import variants
    one=dict(name='Alex Example',title='CFO',concept='finance.cfo')
    assert variants([one,dict(one,name='Alex J Example')])
    assert not variants([one,dict(one,name='Alex J Example',title='Group CFO')])
    news=dict(title='Company news',url='https://news.example.org/article',
              excerpt='Alex Example resigned from '+COMPANY+' on 2022-01-01')
    item=dict(company_domain='example.org',company_name=COMPANY,id='abc')
    held=recover(item,[dict(url=URL,html=BIO)],[news],'UNKNOWN',enhanced=True)
    assert not held['rows'] and held['manual_review'][0]['departure']=='2022-01-01'


def test_offline_snapshot_and_directory():
    pytest.importorskip('trafilatura')
    from lead_engine.evidence_search import analyse,directory
    pages=[dict(url=URL+'/news/bio',html=BIO+'<address>Example | Email: contact@pay.example.co.uk</address>'),
           dict(url=URL,html='<url><loc>https://example.org/team/management</loc></url>')]
    report=analyse('Example Ltd','example.org',pages)
    assert report['pages'][0]['domains'][0]['same_registrable_domain'] is False
    assert report['pages'][1]['links']==[URL+'/management']
    assert 'alex.example@' not in json.dumps(report)
    html='<table><tr><th>Approval_Number</th><th>Premises Trading Name</th><th>County</th></tr>'
    html+='<tr><td>123</td><td>Example</td><td>Cork</td></tr></table>'
    assert list(directory(html,'Example Ltd'))[0]['county']=='Cork'


def test_independent_source_boundaries():
    def handle(req):
        def respond(body,code=200):
            return httpx.Response(code,stream=httpx.ByteStream(json.dumps(body).encode()))
        if req.url.path.endswith('collinfo.json'):
            return respond([dict(id='CC-MAIN-2026-01')])
        if req.url.path.endswith('-index'):
            return httpx.Response(200,stream=httpx.ByteStream(
                b'{"url":"https://elsewhere.org/team"}\n{"url":"https://example.org/team"}'))
        if req.url.host=='api.gleif.org':
            entity=dict(legalName=dict(name=COMPANY),registeredAt=dict(id='RA123456'),registeredAs='123',
                        status='ACTIVE',otherNames=[dict(name='Earlier',type='PREVIOUS_LEGAL_NAME')])
            return respond(dict(data=[dict(id='LEI',attributes=dict(entity=entity))]))
        if req.url.host=='api.ted.europa.eu':
            return respond(dict(notices=[{'publication-number':'123-2025','winner-name':[COMPANY]},
                                         {'publication-number':'888-2025','winner-name':['Another']}]))
        if req.url.host=='api.gdeltproject.org':
            return respond({},503)
        pytest.fail('Unexpected destination')
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        runs=discover(client,COMPANY,'example.org',SOURCES,('RA123456','123'))
        assert [r['state'] for r in runs]==['ok','ok','ok','HTTPStatusError']
        assert runs[0]['candidates']==[dict(url=URL,observed='')]
        assert runs[1]['candidates'][0]['other_names'][0]['kind']=='PREVIOUS_LEGAL_NAME'
        assert len(runs[2]['candidates'])==1 and runs[2]['candidates'][0]['role']=='supplier'
        assert discover(client,COMPANY,'example.org',['gleif'],('other','123'))[0]['state']=='empty'
        with pytest.raises(ValueError):
            discover(client,'alex@example.org','example.org',SOURCES)


def test_repeated_profile_link_and_split_headings_stay_in_one_employer_card():
    raw=BIO.replace('Alex Example','Alex</h3><h3>Example').replace('CFO','CFO, Example Foods')
    raw=raw.replace('</article>','<a href="https://www.linkedin.com/in/alex-example-888/">More</a></article>')
    def parse(html,employer):
        return linked_biographies(html.encode(),'example.org',['finance.cfo'],employers=(employer,))
    result=parse(raw,'Example Foods Ltd')
    assert len(result)==1
    assert (result[0]['name'],result[0]['title'])==('Alex Example','CFO')
    assert not parse(raw,'Unrelated Holdings')
    assert not parse(raw.replace('CFO, Example Foods','CFO, Example Foods Ireland'),'Example Foods')
    assert not parse(raw.replace('alex-example-888/','another-profile/'),'Example Foods')
