from datetime import timedelta
import httpx,pytest
from sqlalchemy import select
from lead_engine.publisher_discovery import Approval,discover,locator_rows,live_search,proposals,activate,search_runs,candidates
from lead_engine.contact_queue import run_request,register,cancel
from lead_engine.production_store import utcnow,source_policies
from lead_engine.store import claims
from test_contact_v05 import fixture,source_html
from test_multisource import approval

def permission(provider='brave',limit=1):
    return Approval(provider,'synthetic operator','synthetic provider terms review',(utcnow()+timedelta(days=1)).isoformat(),limit,limit,True,True)
def test_discovery_does_not_authorise_new_hosts(prod_store,seeded):
    store=prod_store;company,ident,_,_=fixture(store,seeded)
    seen=[]
    def searcher(a,q):
        seen.append(q)
        assert 'Synthetic Industrial Foods Ltd' in q and 'Synthetic Person' not in q
        return ['https://example.org/team','https://trade.example.net/news/appointment','https://trade.example.net/news/appointment','https://www.linkedin.com/in/synthetic','https://127.0.0.1/team','https://evil.internal/team','https://example.org/team?token=x','https://example.org/team/login']
    def fetcher(p,_):
        assert p['url']=='https://example.org/team'
        return source_html(),{}
    r=run_request(store,ident,search_approval=permission(),searcher=searcher,fetcher=fetcher)
    assert r['publisher_discovery']['publisher_candidates']==2
    assert r['publisher_discovery']['live_queries_completed']==0
    assert r['jobs']=={'completed':1}
    with store.engine.connect() as c:
        props=proposals(store,c,ident);assert len(props)==2
        third=next(p for p in props if p['publisher']=='trade.example.net')
        assert third['approval_state']=='review_required'
        assert len(list(c.execute(select(source_policies))))==1
    with pytest.raises(PermissionError):activate(store,third['id'],approval(company,'new-source',third['url'],{'publisher_kind':'third_party','paths':['/news'],'max_documents':1}))
    run_request(store,ident,search_approval=permission(),searcher=lambda *_:pytest.fail('Repeated search'),fetcher=lambda *_:pytest.fail('Repeated fetch'))
    assert len(seen)==1
    register(store,approval(company,'reviewed-new-source',third['url'],{'publisher_kind':'third_party','paths':['/news'],'max_documents':1}))
    def new_fetch(p,_):
        assert p['url'] in {third['url'],'https://trade.example.net/robots.txt'}
        return (b'User-agent: *\nDisallow:\n' if p['url'].endswith('/robots.txt') else source_html()),{}
    r=run_request(store,ident,search_approval=permission(),searcher=lambda *_:pytest.fail('Repeated search'),fetcher=new_fetch)
    assert r['jobs']=={'completed':2}
    with store.engine.connect() as c:
        assert next(p for p in proposals(store,c,ident) if p['publisher']=='trade.example.net')['approval_state']=='approved'

def test_search_cancellation_fences_publish(prod_store,seeded):
    _,ident,_,_=fixture(prod_store,seeded)
    def searcher(a,q):
        cancel(prod_store,ident)
        return ['https://example.org/team']
    r=discover(prod_store,ident,permission(),searcher=searcher)
    assert r['states']=={'blocked':1} and r['publisher_candidates']==0

def test_fixed_provider_requests(monkeypatch):
    for provider,key,path in [('brave','KW_BRAVE_SEARCH_API_KEY','/res/v1/web/search'),('parallel','KW_PARALLEL_API_KEY','/v1/search')]:
        monkeypatch.setenv(key,'synthetic-test-secret')
        def transport(req):
            assert req.url.path==path
            if provider=='brave':
                assert req.headers['X-Subscription-Token']=='synthetic-test-secret'
                return httpx.Response(200,json={'web':{'results':[{'url':'https://example.org/team','description':'not persisted'}]}})
            assert req.headers['x-api-key']=='synthetic-test-secret'
            return httpx.Response(200,json={'results':[{'url':'https://example.org/team'}]})
        with httpx.Client(transport=httpx.MockTransport(transport)) as client:
            assert live_search(permission(provider),'Synthetic Company leadership',client=client)==['https://example.org/team']

def test_approval_and_locator_negatives():
    from dataclasses import replace
    with pytest.raises(PermissionError):replace(permission(),provider_cap_confirmed=False).validate()
    with pytest.raises(ValueError):replace(permission(),daily_limit=101).validate()
    assert locator_rows(['https://www.linkedin.com/in/synthetic','http://example.org/team','https://example.org/team/../hidden','https://facebook.com/company/example','https://10.1.1.1/team','https://example.org/team?secret=x'],'example.org')==[]
