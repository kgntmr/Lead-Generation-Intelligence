from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json

import httpx
import pytest

from lead_engine.research_index import ResearchIndex
from lead_engine.search_manager import Batch, Budget, LIMITS, managed
from lead_engine.search_sources import Sources
from lead_engine.yacy_index import publish
from test_research_upgrade import COMPANY,DOMAIN,PROFILE,TEAM


@pytest.fixture
def index(tmp_path):
    return ResearchIndex(tmp_path/'usage.sqlite')


def test_persistent_concurrent_reservations_and_rollover(tmp_path,monkeypatch):
    stamp=[datetime(2026,1,30,13,tzinfo=timezone.utc).timestamp()]
    monkeypatch.setitem(LIMITS,'you',(2,3,0))
    def ledger():
        return Budget(ResearchIndex(tmp_path/'usage.sqlite',clock=lambda:stamp[0]))
    quota=ledger()
    with ThreadPoolExecutor(5) as pool:
        results=list(pool.map(lambda i:quota.reserve('you',str(i)),range(10)))
    assert results.count(None)==2 and results.count('daily_limit')==8
    stamp[0]+=86400
    assert ledger().reserve('you','another') is None
    assert quota.reserve('you','another')=='duplicate'
    assert quota.reserve('you','unique')=='monthly_limit'
    stamp[0]+=86400
    assert ledger().reserve('you','another') is None


def test_cooldown_does_not_spend_a_call_or_cache_partial_runs(index):
    attempts=[]
    def fetch(source,*_):
        attempts.append(source)
        return Batch([],'http_429') if source=='you' else Batch([PROFILE])
    options=dict(providers=['you','parallel'],index=index,fetch=fetch,budget=2)
    result=managed(COMPANY,DOMAIN,[],**options)
    assert attempts==['you','parallel']
    assert result['rows'][0]['contact_first_name']=='Ana'
    assert result['search']['failure']=='partial' and not result['search']['paid_requests']
    assert managed(COMPANY,DOMAIN,[],**options)['search']['dispatched']==0
    assert Budget(index).reserve('you','different')=='cooldown'


def test_paired_search_reuses_responses_and_filters_snippet_email(index):
    jobs=[]
    def fetch(provider,company,domain,job):
        jobs.append(job)
        return Batch([PROFILE,dict(TEAM,excerpt=TEAM['excerpt']+'\nPRIVATE_SENTINEL')])
    options=dict(providers=['parallel','mwmbl','mwmbl'],index=index,fetch=fetch,
                 budget=2,compare=True,research=True)
    report=managed(COMPANY,DOMAIN,[],**options)
    assert len(jobs)==2 and jobs[0]==jobs[1] and len(jobs[0]['search_queries'])==1
    assert [r['unique'] for r in report['methodology']['runs']]==[2,0]
    assert set(report['comparison'])=={'parallel','mwmbl'}
    assert report['rows'][0]['contact_email_address']==''
    assert b'PRIVATE_SENTINEL' not in index.path.read_bytes()
    hit=managed(COMPANY,DOMAIN,[],**options)
    assert hit['index_hit'] and hit['search']['dispatched']==0 and len(jobs)==2


def test_stop_after_employer_evidence_and_unmatched_roles(index):
    from test_evidence_search import BIO
    pytest.importorskip('rapidfuzz')
    def fail(*_):
        pytest.fail('A complete local contact should stop the search')
    pages=[dict(url='https://example.org/team',html=BIO)]
    result=managed(COMPANY,DOMAIN,pages,providers=['you'],index=index,fetch=fail,enhanced=True)
    assert result['search']['stop']=='supported_contact' and not result['search']['dispatched']
    other=managed(COMPANY,DOMAIN,pages,providers=['you'],index=index,enhanced=True,
                  fetch=lambda *_:Batch([]),budget=1,function='it')
    assert other['search']['dispatched']==1


def test_no_live_fallback_in_replay_or_invalid_company(index):
    def fail(*_):
        pytest.fail('No dispatch allowed')
    opts=dict(providers=['parallel'],index=index,fetch=fail)
    for name in ['a@example.org','https://example.org','Company\nsecret','Company !bing']:
        with pytest.raises(ValueError):
            managed(name,DOMAIN,[],**opts)
    with pytest.raises(ValueError):
        managed(COMPANY,DOMAIN,[],frozen={},**opts)
    with pytest.raises(ValueError):
        managed(COMPANY,DOMAIN,[],providers=['paid'],index=index,fetch=fail)
    report=managed(COMPANY,DOMAIN,[],providers=['parallel'],index=None,fetch=None,frozen={2:[PROFILE]})
    assert report['search']['dispatched']==0 and report['search']['failure']=='partial'
    assert report['methodology']['runs'][-1]['state']=='missing_batch'


def response(data,status=200,headers=None):
    raw=data if isinstance(data,bytes) else json.dumps(data).encode()
    return httpx.Response(status,stream=httpx.ByteStream(raw),headers=headers)


def test_anonymous_mcp_and_mwmbl_contracts():
    def handle(req):
        assert 'authorization' not in req.headers and 'x-api-key' not in req.headers
        if req.url.host=='api.mwmbl.org':
            assert req.url.params['q']=='Example finance'
            return response(dict(results=[dict(url=PROFILE['url'],title=PROFILE['title'],
                                                content='<b>'+PROFILE['excerpt']+'</b>')]))
        assert str(req.url)=='https://api.you.com/mcp/free'
        rpc=json.loads(req.content)
        if rpc['method']=='initialize':
            result=dict(protocolVersion='2025-03-26')
        elif rpc['method']=='notifications/initialized':
            return response(b'',202)
        else:
            assert rpc['params']==dict(name='you-search',arguments=dict(query='Example finance',count=10))
            result=dict(structuredContent=dict(results=dict(web=[
                dict(url=PROFILE['url'],title=PROFILE['title'],snippets=[PROFILE['excerpt']])])))
        return response(dict(id=rpc['id'],result=result))
    with Sources(transport=httpx.MockTransport(handle)) as fetch:
        for provider in ['you','mwmbl']:
            result=fetch(provider,COMPANY,DOMAIN,dict(search_queries=['Example finance']))
            assert result.rows==[PROFILE] and not result.failure


def test_non_http_rate_limit_and_redirect():
    calls=[]
    def handle(req):
        calls.append(req.url.host)
        if req.url.host=='api.mwmbl.org':
            return response(b'',307,{'location':'https://elsewhere.org/'})
        msg=json.loads(req.content)
        if 'id' not in msg:
            return response(b'',202)
        result=dict(protocolVersion='2025-03-26') if msg['method']=='initialize' else dict(
            isError=True,content=[dict(type='text',text='Rate limited by You.com API')])
        return response(dict(id=msg['id'],result=result))
    with Sources(transport=httpx.MockTransport(handle)) as fetch:
        job=dict(search_queries=['company'])
        assert fetch('you',COMPANY,DOMAIN,job).failure=='http_429'
        assert fetch('mwmbl',COMPANY,DOMAIN,job).failure=='http_307'
        assert set(calls)=={'api.you.com','api.mwmbl.org'}


def test_archives_and_local_index_supply_locators_only(index):
    source='https://example.org/team'
    def handle(req):
        if req.url.host=='index.commoncrawl.org':
            if req.url.path=='/collinfo.json':
                return response([dict(id='CC-MAIN-2026-01')])
            return response(dict(url=source,timestamp='20200601'))
        if req.url.host=='web.archive.org':
            return response([['original','timestamp'],[source,'20200102'],
                             ['https://example.org/robots.txt','20200103'],
                             ['https://elsewhere.org/team','20200103']])
        if req.url.host=='api.gdeltproject.org':
            return response(dict(articles=[dict(url='https://news.example.org/article',seendate='20240101')]))
        assert req.url.host=='127.0.0.1' and req.url.port==18090
        assert req.url.params['resource']=='local' and req.url.params['verify']=='false'
        return response(dict(channels=[dict(items=[dict(link=source,description=PROFILE['excerpt']),
                                                 dict(link='https://different.org/team')])]))
    with Sources(transport=httpx.MockTransport(handle)) as fetch:
        result=managed(COMPANY,DOMAIN,[],index=index,fetch=fetch,
                       providers=['yacy','gdelt','wayback','commoncrawl'])
    assert len(result['locators'])==4 and not result['rows']
    assert all(r['review']=='pending' for r in result['locators'])
    assert result['search']['dispatched']==4


def test_local_search_errors_and_oversized_content():
    def handle(req):
        if req.url.host=='127.0.0.1':
            assert req.url.port==18088 and req.url.params['format']=='json'
            return response(dict(results=[],unresponsive_engines=[['source','error']]))
        return response(b'x'*2_000_001)
    with Sources(transport=httpx.MockTransport(handle)) as fetch:
        job=dict(search_queries=['example'])
        assert fetch('searxng',COMPANY,DOMAIN,job).failure=='upstream_unavailable'
        assert fetch('mwmbl',COMPANY,DOMAIN,job).failure=='invalid_response'


def test_yacy_retains_bounded_taxonomy_and_no_personal_content():
    url='https://example.org/about'
    def handle(req):
        assert req.url.host=='127.0.0.1' and req.url.port==18090
        assert b'Finance Director' in req.content and b'Ana Green' not in req.content
        assert b'@example.org' not in req.content and b'Chief Executive Officer' not in req.content
        return response({'countsuccess':1,'countfail':0,'item-0':{'url':url}})
    pages=[dict(url=url,html='<p>Ana Green, Finance Director ana@example.org</p><p hidden>CEO</p>')]
    assert publish(COMPANY,DOMAIN,pages,'a'*32,transport=httpx.MockTransport(handle))==1
    with pytest.raises(ValueError):
        publish(COMPANY,'other.org',pages,'a'*32)


def test_common_crawl_collection_receipt_reused_across_employers(index):
    requests=[]
    def handle(req):
        requests.append(req.url.path)
        if req.url.path=='/collinfo.json':
            return response([dict(id='CC-MAIN-2026-01')])
        return response(dict(url='https://example.org/robots.txt',timestamp='202207'))
    with Sources(transport=httpx.MockTransport(handle),index=index) as sources:
        for host in ['example.org','other.org']:
            batch=sources('commoncrawl',COMPANY,host,{})
            assert not batch.failure and not batch.rows
    assert requests==['/collinfo.json','/CC-MAIN-2026-01-index','/CC-MAIN-2026-01-index']


def test_frozen_company_only_trial_uses_equal_batches(tmp_path):
    from lead_engine.profile_recovery import run
    from lead_engine.contact_benchmark import read_json,sha
    ident='c'*24
    inputs=tmp_path/'inputs.json'
    pages=tmp_path/'pages.json'
    mx=tmp_path/'mx.json'
    inputs.write_text(json.dumps(dict(items=[dict(id=ident,company_domain=DOMAIN,company_name=COMPANY)],
                                      reference_sha256='company-only')))
    pages.write_text(json.dumps({ident:[]}))
    mx.write_text('{}')
    for batch in (2,0,1,8,9):
        (tmp_path/f'{ident}-{batch}.json').write_text(json.dumps([PROFILE]))
    for variant in ('control_method','managed_method'):
        out=tmp_path/(variant+'.json')
        run(inputs,pages,tmp_path,mx,out,'a'*40,**{variant:'baseline'})
        result=read_json(out)
        assert result['predictions'][0]['rows'][0]['contact_first_name']=='Ana'
        assert len(result['results_sha256'])==5
        assert read_json(out.with_suffix('.freeze.json'))['predictions_sha256']==sha(out)
