"""W1: the automatic path from a request to contact research, without search.

Synthetic fixtures only (example-style domains, no real companies or people).
"""
import json
from datetime import timedelta
import pytest
from sqlalchemy import select
from lead_engine.acquisition import HTTPStatusError
from lead_engine.contact_queue import run_request, request_wake
from lead_engine.contact_export import project_company
from lead_engine.demand import LeadRequest, submit, step, status
from lead_engine.discovery_scope import reviewed_websites
from lead_engine.production_store import utcnow, source_policies
from lead_engine.site_resolution import Approval, resolve_request, import_recognition
from lead_engine.store import claims, runs, key
from lead_engine import independent

SITE = 'syntheticindustrialfoods.ie'
HOME = ('<html><head><title>Synthetic Industrial Foods</title></head><body><main>'
        '<p>Synthetic Industrial Foods Ltd, food manufacturing in Ireland.</p>'
        '<p>Contact us at info@' + SITE + '</p>'
        '<footer>Synthetic Industrial Foods Ltd. Registered in Ireland No. 900001. &copy; 2026</footer>'
        '</main></body></html>').encode()
PERSON = {'@context': 'https://schema.org', '@type': 'Person', 'name': 'Synthetic Contact', 'givenName': 'Synthetic',
          'familyName': 'Contact', 'jobTitle': 'CFO', 'email': 'synthetic.contact@' + SITE,
          'worksFor': {'@type': 'Organization', 'name': 'Synthetic Industrial Foods Ltd'}}
CONTACT = ('<html><body><main><script type="application/ld+json">' + json.dumps(PERSON) + '</script>'
           '<p>Published 12 March 2026</p></main></body></html>').encode()


def approval(**kw):
    base = dict(approved_by='synthetic owner', permission_ref='O3 synthetic', expires_at=(utcnow() + timedelta(days=7)).isoformat(),
                max_companies=10, max_fetches=60)
    base.update(kw)
    return Approval(**base)


def site_fetcher(pages, calls=None):
    def fetch(policy, _runtime):
        url = policy['url']
        if calls is not None:
            calls.append(url)
        if url in pages:
            return pages[url], {}
        raise HTTPStatusError(404)
    return fetch


def cold_request(store, seeded, *, count=1):
    with store.engine.begin() as c:
        store.claim(c, seeded['a'], 'registry_observation', {'status': 'Normal', 'sector_candidate': 'manufacturing'},
                    seeded['snap'], 'registry', status='observed')
    body = LeadRequest(count=count, request_key='w1-fixture-' + str(count), account_ids=[seeded['a']], only_new=False)
    ident = submit(store, 'synthetic-owner', body)
    step(store, 'synthetic-owner', ident)
    request_wake(store, 'synthetic-owner', ident)
    return ident, body


def test_cold_start_reaches_contact_research_without_search(prod_store, seeded):
    store = prod_store
    ident, body = cold_request(store, seeded)
    pages = {f'https://{SITE}/': HOME, f'https://{SITE}/contact': CONTACT}
    calls = []
    out = resolve_request(store, ident, approval(), fetcher=site_fetcher(pages, calls))
    assert out['outcomes'] == {'verified': 1}
    r = run_request(store, ident, fetcher=site_fetcher(pages, calls))
    with store.engine.connect() as c:
        assert reviewed_websites(c, seeded['a']) == {SITE}
        policies = list(c.execute(select(source_policies)).mappings())
        assert {p['url'] for p in policies} >= {f'https://{SITE}/', f'https://{SITE}/contact'}
        roles = [json.loads(x['value_json']) for x in c.execute(select(claims).where(claims.c.predicate == 'works_at')).mappings()]
    # Contact research actually ran on the verified site (no search, no operator step).
    assert r['documents_researched'] >= 1 and r['candidate_observations'] >= 1
    assert roles and roles[0]['title'] == 'CFO'
    assert roles[0]['evidence_date'] == '2026-03-12' and roles[0]['evidence_date_basis'] == 'dated_news'
    assert roles[0]['source_category'] == 'first_party'
    # Named roles still need the existing human review before export (unchanged).
    with store.engine.connect() as c:
        assert project_company(store, c, seeded['a'], body, ident)[0]['contact_display_name'] == ''
    # A repeat wake neither re-resolves the site nor replays collection.
    before = len(calls)
    again = resolve_request(store, ident, approval(), fetcher=site_fetcher(pages, calls))
    assert again['outcomes'] == {'already_resolved': 1} and again['fetches'] == 0
    run_request(store, ident, fetcher=lambda *_: pytest.fail('Unexpected replay'))


def test_unverified_and_conflicting_sites_never_reach_contact_stage(prod_store, seeded):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    other = HOME.replace(b'No. 900001', b'No. 123456')
    resolve_request(store, ident, approval(), fetcher=site_fetcher({f'https://{SITE}/': other}))
    r = run_request(store, ident, fetcher=lambda *_: pytest.fail('No collection without a verified site'))
    with store.engine.connect() as c:
        assert reviewed_websites(c, seeded['a']) == set()
        assert not list(c.execute(select(source_policies)))
        attempt = [json.loads(v) for v in c.execute(select(claims.c.value_json).where(claims.c.predicate == 'site_resolution')).scalars()]
    assert attempt and attempt[0]['status'] == 'conflict'
    assert r['state'] == 'blocked_no_approved_sources'


def test_robots_disallow_and_fetch_budget_are_enforced(prod_store, seeded):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    calls = []
    pages = {f'https://{SITE}/robots.txt': b'User-agent: *\nDisallow: /\n', f'https://{SITE}/': HOME}
    out = resolve_request(store, ident, approval(), fetcher=site_fetcher(pages, calls))
    assert f'https://{SITE}/' not in calls
    assert out['fetches'] <= 60
    tight = resolve_request(store, ident, approval(max_fetches=1), fetcher=site_fetcher({}, []))
    assert tight['fetches'] <= 1


def test_contact_worker_never_resolves_sites_itself(prod_store, seeded, monkeypatch):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    monkeypatch.delenv('KW_FIRST_PARTY_APPROVAL', raising=False)
    assert Approval.from_env() is None
    r = run_request(store, ident, fetcher=lambda *_: pytest.fail('Worker must not fetch candidate sites'))
    assert r['state'] == 'blocked_no_approved_sources'
    from lead_engine.site_resolution import pending_requests
    with store.engine.connect() as c:
        assert ident in pending_requests(c)


def test_recognition_import_prioritises_selection(prod_store, seeded):
    store = prod_store
    listing = ('<html><body><main><table><tr><td>Synthetic Packaging Ltd</td>'
               '<td><a href="https://syntheticpackaging.ie/">site</a></td></tr></table></main></body></html>').encode()
    lists = ({'url': 'https://awards.example.org/2026', 'list_id': 'synthetic-awards', 'year': 2026},)
    result = import_recognition(store, approval(recognition_lists=lists),
                                fetcher=site_fetcher({'https://awards.example.org/2026': listing}))
    assert result[0]['state'] == 'imported' and result[0]['resolved'] == 1
    with store.engine.begin() as c:
        for ent in (seeded['a'], seeded['b']):
            store.claim(c, ent, 'registry_observation', {'status': 'Normal', 'sector_candidate': 'manufacturing'},
                        seeded['snap'], 'registry ' + ent, status='observed')
    body = LeadRequest(count=1, request_key='w1-priority', only_new=False)
    ident = submit(store, 'synthetic-owner', body)
    step(store, 'synthetic-owner', ident)
    selected = status(store, 'synthetic-owner', ident)['selected_companies']
    assert selected >= 1
    picked = [x['id'] for x in status(store, 'synthetic-owner', ident)['provisional']]
    assert picked[0] == seeded['b']


def test_cro_refresh_supersedes_absent_companies(prod_store, seeded, tmp_path):
    from lead_engine.ingestion import import_cro
    store = prod_store
    first = tmp_path / 'c1.csv'
    first.write_text('company_num,company_name,company_status,nace_v2_code\n900001,Synthetic Industrial Foods Ltd,Normal,10.11\n', encoding='utf-8')
    import_cro(store, first)
    with store.engine.begin() as c:
        c.execute(runs.update().values(finished_at=(utcnow() - timedelta(days=1)).isoformat()))
        from lead_engine.store import snapshots
        c.execute(snapshots.update().where(snapshots.c.source_id == 'S01').values(retrieved_at=(utcnow() - timedelta(days=1)).isoformat()))
        c.execute(claims.update().where(claims.c.predicate == 'registry_observation').values(observed_at=(utcnow() - timedelta(days=1)).isoformat()))
    body = LeadRequest(count=1, request_key='w1-refresh-a', only_new=False)
    a = submit(store, 'synthetic-owner', body);step(store, 'synthetic-owner', a)
    assert status(store, 'synthetic-owner', a)['selected_companies'] == 1
    second = tmp_path / 'c2.csv'
    second.write_text('company_num,company_name,company_status,nace_v2_code\n900002,Synthetic Packaging Ltd,Normal,10.11\n', encoding='utf-8')
    import_cro(store, second)
    b = submit(store, 'synthetic-owner', LeadRequest(count=5, request_key='w1-refresh-b', only_new=False));step(store, 'synthetic-owner', b)
    names = {x['company'] for x in status(store, 'synthetic-owner', b)['provisional']}
    assert 'Synthetic Industrial Foods Ltd' not in names and 'Synthetic Packaging Ltd' in names
    with store.engine.connect() as c:
        from lead_engine.corpus import corpus_state
        s = corpus_state(c)
    assert s['refresh_due'] is False and '--refresh' in s['refresh_command']


def test_mailbox_stage_is_off_at_zero_and_controlled_only(prod_store, seeded, monkeypatch):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    monkeypatch.delenv('KW_ZEROBOUNCE_APPROVAL', raising=False)
    assert independent.Approval.from_env() is None
    # A zero budget cannot even be approved.
    monkeypatch.setenv('KW_ZEROBOUNCE_APPROVAL', json.dumps({'version': 'v', 'approved_by': 'o', 'dpa_reference': 'pending',
        'expires_at': (utcnow() + timedelta(days=1)).isoformat(), 'max_requests': 1, 'max_cents': 0, 'per_request_cents': 0, 'enabled': True}))
    with pytest.raises(PermissionError):
        independent.Approval.from_env()
    ok = independent.Approval(version='v', approved_by='o', dpa_reference='d', expires_at=(utcnow() + timedelta(days=1)).isoformat(),
                              max_requests=1, max_cents=1, per_request_cents=1, enabled=True, controlled_addresses=('a@example.org',))
    assert independent.verify_request(store, ident, ok, transport=lambda *_: pytest.fail('No provider call'))['state'] == 'controlled_only'


def test_export_reports_obfuscated_origin(prod_store, seeded):
    store = prod_store
    ident, body = cold_request(store, seeded)
    with store.engine.begin() as c:
        store.claim(c, seeded['a'], 'email_obfuscation', {'url': f'https://{SITE}/contact'}, seeded['snap'], 'cf', status='observed')
    with store.engine.connect() as c:
        row = project_company(store, c, seeded['a'], body, ident)[0]
    assert row['contact_email_origin'] == 'unknown' and row['contact_email_address_status'] == 'obfuscated_on_site'


def test_corroborated_address_backfill_unlocks_existing_contact_pipeline(prod_store, seeded, tmp_path):
    from lead_engine.ingestion import import_cro
    from lead_engine.site_identity import eircode_digest
    st=prod_store
    path=tmp_path/'registry.csv'
    path.write_text('company_num,company_name,company_status,nace_v2_code,eircode\n900001,Synthetic Industrial Foods Ltd,Normal,10.11,F91 X2Y3\n',encoding='utf-8')
    first=import_cro(st,path)
    replay=import_cro(st,path,identity_evidence=True)
    assert replay['identity_backfilled'] and replay['unique_candidates']==first['unique_candidates']
    assert import_cro(st,path,identity_evidence=True)['replayed']
    with st.engine.connect() as c:
        rows=[json.loads(v) for v in c.execute(select(claims.c.value_json).where(claims.c.predicate=='registry_site_identity')).scalars()]
        assert rows==[{'registration':'900001','registered_eircode':eircode_digest('F91 X2Y3')}]
    ident=submit(st,'synthetic-owner',LeadRequest(count=1,request_key='w2-address',account_ids=[seeded['a']],only_new=False))
    step(st,'synthetic-owner',ident);request_wake(st,'synthetic-owner',ident)
    home=HOME.replace(b'Registered in Ireland No. 900001.',b'Factory address: F91 X2Y3.')
    outcome=resolve_request(st,ident,approval(),fetcher=site_fetcher({f'https://{SITE}/':home,f'https://{SITE}/contact':CONTACT}))
    assert outcome['outcomes']=={'verified':1}
    with st.engine.connect() as c:
        assert reviewed_websites(c,seeded['a'])=={SITE}
        values=[json.loads(v) for v in c.execute(select(claims.c.value_json).where(claims.c.predicate=='site_resolution')).scalars()]
        assert any(v['basis']=='corroborated_address' and v['corroborating_claim_ids'] for v in values)
        assert list(c.execute(select(source_policies)))


def test_corroboration_requires_brand_address_or_two_independent_publishers():
    from lead_engine.site_identity import verify_site,eircode_digest
    name='Synthetic Industrial Foods Ltd';url='https://'+SITE+'/'
    home=HOME.replace(b'Registered in Ireland No. 900001.',b'Factory address: F91 X2Y3.')
    def check(raw=home,**kw):
        return verify_site([(url,raw)],name,cro_number='900001',**kw)
    assert check(registered_eircode=eircode_digest('F91 X2Y3'))['basis']=='corroborated_address'
    assert check(registered_eircode=eircode_digest('D01 X2Y3'))['status']=='unverified'
    assert check()['status']=='unverified'
    assert check(home.replace(b'<title>Synthetic Industrial Foods</title>',b'<title>Unrelated brand</title>'),registered_eircode=eircode_digest('F91 X2Y3'))['status']=='unverified'
    d=[{'domain':SITE,'publisher':x,'source_url':'https://'+x+'/list'} for x in ('directory.example','association.example')]
    assert check(sector='manufacturing',directory_evidence=d)['basis']=='corroborated_directories'
    assert check(sector='manufacturing',directory_evidence=d[:1]*2)['status']=='unverified'
    assert check(sector='manufacturing',directory_evidence=[{**x,'domain':'other.example'} for x in d])['status']=='unverified'
    assert check(sector='wholesale',directory_evidence=d)['status']=='unverified'
    assert check(home.replace(b'Factory address: F91 X2Y3.',b'Company number: 123456. F91 X2Y3.'),registered_eircode=eircode_digest('F91 X2Y3'),sector='manufacturing',directory_evidence=d)['status']=='conflict'


def test_approved_directory_links_corroborate_after_rule_upgrade(prod_store, seeded, tmp_path):
    from lead_engine.ingestion import import_cro
    from lead_engine.site_resolution import recognition_evidence
    from lead_engine.store import entities
    st=prod_store
    path=tmp_path/'registry.csv'
    path.write_text('company_num,company_name,company_status,nace_v2_code\n900001,Synthetic Industrial Foods Ltd,Normal,10.11\n',encoding='utf-8')
    import_cro(st,path)
    urls=('https://directory.example.org/members','https://association.example.net/members')
    html=('<html><main><table><tr><td><a href="https://'+SITE+'/">Synthetic Industrial Foods Ltd</a></td></tr></table></main></html>').encode()
    lists=tuple({'url':u,'list_id':'directory-'+str(i),'year':2026} for i,u in enumerate(urls))
    out=import_recognition(st,approval(recognition_lists=lists),fetcher=site_fetcher({u:html for u in urls}))
    assert all(r['resolved']==1 for r in out)
    with st.engine.begin() as c:
        company=c.execute(select(entities).where(entities.c.id==seeded['a'])).mappings().one()
        assert len({d['publisher'] for d in recognition_evidence(c,company)})==2
        # The old rule failed this company. It may be retried once under v2.
        st.claim(c,seeded['a'],'site_resolution',{'domain':None,'status':'unverified'},seeded['snap'],'legacy attempt',status='observed')
    ident=submit(st,'synthetic-owner',LeadRequest(count=1,request_key='w2-directories',account_ids=[seeded['a']],only_new=False))
    step(st,'synthetic-owner',ident)
    home=HOME.replace(b'Registered in Ireland No. 900001.',b'')
    calls=[]
    result=resolve_request(st,ident,approval(),fetcher=site_fetcher({f'https://{SITE}/':home},calls))
    assert result['outcomes']=={'verified':1}
    with st.engine.connect() as c:
        assert reviewed_websites(c,seeded['a'])=={SITE}
        values=[json.loads(v) for v in c.execute(select(claims.c.value_json).where(claims.c.predicate=='site_resolution')).scalars()]
        assert any(v.get('basis')=='corroborated_directories' and len(v['corroborating_claim_ids'])>=3 for v in values)


def test_recent_legacy_cro_import_requires_identity_backfill(prod_store, tmp_path):
    from lead_engine.ingestion import import_cro
    from lead_engine.live_cro import refresh_due
    st = prod_store
    path = tmp_path / 'registry-identity.csv'
    path.write_text('company_num,company_name,company_status,nace_v2_code,eircode\n900001,Synthetic Industrial Foods Ltd,Normal,10.11,F91 X2Y3\n', encoding='utf-8')
    import_cro(st, path)
    # A recent legacy snapshot has no address identity marker. The normal
    # scheduled owner bootstrap must not skip the one-time backfill.
    assert refresh_due(st) is True
    result = import_cro(st, path, identity_evidence=True)
    assert result['identity_backfilled'] and result['site_identity_addresses'] == 1
    assert refresh_due(st) is False
    # The normal age-based refresh still applies after the upgrade.
    with st.engine.begin() as c:
        c.execute(runs.update().where(runs.c.source_id == 'S01').values(
            finished_at=(utcnow() - timedelta(hours=21)).isoformat()))
    assert refresh_due(st) is True


def test_adaptive_navigation_finds_registration_and_contact_on_nonstandard_paths(prod_store, seeded):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    root = 'https://' + SITE
    privacy = root + '/information/data-protection-notice'
    contact = root + '/company/get-in-touch'
    hidden = root + '/private/legal'
    outside = 'https://other.example.org/privacy'
    home = HOME.replace(b'Registered in Ireland No. 900001.', b'').replace(
        b'</footer>', b'</footer><a href="/information/data-protection-notice">Privacy policy</a>'
        b'<a href="/company/get-in-touch">Contact us</a>'
        b'<a href="/private/legal">Legal notice</a>'
        b'<a href="https://other.example.org/privacy">Privacy</a>'
        b'<a href="/legal?redirect=elsewhere">Legal</a>')
    pages = {
        root + '/robots.txt': b'User-agent: *\\nDisallow: /private/\\n'.replace(b'\\n', b'\n'),
        root + '/': home,
        privacy: b'<html><body>Synthetic Industrial Foods Ltd. Company registration number: 900001.</body></html>',
        contact: CONTACT,
    }
    calls = []
    out = resolve_request(store, ident, approval(), fetcher=site_fetcher(pages, calls))
    assert out['outcomes'] == {'verified': 1}
    assert privacy in calls and contact in calls
    assert calls.index(privacy) < calls.index(root + '/contact')
    assert hidden not in calls and outside not in calls
    assert not any('?' in url for url in calls)
    with store.engine.connect() as c:
        assert reviewed_websites(c, seeded['a']) == {SITE}
        urls = set(c.execute(select(source_policies.c.url)).scalars())
        assert contact in urls and privacy not in urls
    assert run_request(store, ident, fetcher=site_fetcher(pages))['candidate_observations'] >= 1


def test_adaptive_legal_conflict_vetoes_matching_home_registration(prod_store, seeded):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    root = 'https://' + SITE
    home = HOME.replace(b'</footer>', b'</footer><a href="/compliance/company-disclosure">Legal disclosure</a>')
    pages = {root + '/': home,
             root + '/compliance/company-disclosure': b'<html>Company number: 123456.</html>'}
    calls = []
    resolve_request(store, ident, approval(), fetcher=site_fetcher(pages, calls))
    assert root + '/compliance/company-disclosure' in calls
    with store.engine.connect() as c:
        assert reviewed_websites(c, seeded['a']) == set()
        assert not list(c.execute(select(source_policies)))


def test_adaptive_navigation_honours_redirect_robots_and_budget():
    from lead_engine.site_resolution import Budget, discover_pages, robots_rules, MAX_SITE_PAGES
    root = 'https://' + SITE
    calls = []
    home = ('<html>' + ''.join('<a href="/legal/%d">Legal notice</a>' % i for i in range(50)) +
            '<a href="/about">About</a></html>').encode()
    def fetch(policy, runtime):
        url = policy['url']
        calls.append(url)
        if url == root + '/robots.txt':
            return b'User-agent: *\nDisallow: /restricted/\n', {}
        if url == root + '/':
            return home, {}
        if url == root + '/legal/0':
            return None, {'redirect_target': root + '/restricted/identity'}
        return b'<html>Legal</html>', {}
    a = approval()
    budget = Budget(60)
    rules = robots_rules(SITE, a, budget, fetch)
    pages, _ = discover_pages(SITE, rules, a, budget, fetch)
    assert len(pages) <= MAX_SITE_PAGES
    assert root + '/restricted/identity' not in calls
    assert len(calls) <= 1 + MAX_SITE_PAGES
    assert budget.used == len(calls)


def test_robot_auth_or_rate_limit_is_not_permission():
    from lead_engine.site_resolution import Budget, robots_rules
    for status_code in (401, 403, 429):
        def fetch(*_):
            raise HTTPStatusError(status_code)
        assert robots_rules(SITE, approval(), Budget(2), fetch) is None


def test_homepage_redirect_is_a_new_candidate_not_ownership_evidence(prod_store, seeded):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    other = 'synthetic-trading-brand.example.org'
    calls = []
    def fetch(policy, runtime):
        url = policy['url']
        calls.append(url)
        if url == 'https://' + SITE + '/':
            return None, {'redirect_target': 'https://' + other + '/'}
        if url == 'https://' + other + '/':
            return HOME.replace(SITE.encode(), other.encode()), {}
        raise HTTPStatusError(404)
    out = resolve_request(store, ident, approval(), fetcher=fetch)
    assert out['outcomes'] == {'verified': 1}
    assert calls.index('https://' + other + '/robots.txt') < calls.index('https://' + other + '/')
    with store.engine.connect() as c:
        assert reviewed_websites(c, seeded['a']) == {other}


def test_homepage_redirect_without_identity_never_verifies(prod_store, seeded):
    store = prod_store
    ident, _ = cold_request(store, seeded)
    other = 'unrelated.example.org'
    def fetch(policy, runtime):
        url = policy['url']
        if url == 'https://' + SITE + '/':
            return None, {'redirect_target': 'https://' + other + '/'}
        if url == 'https://' + other + '/':
            return b'<html><title>Unrelated company</title></html>', {}
        raise HTTPStatusError(404)
    resolve_request(store, ident, approval(), fetcher=fetch)
    with store.engine.connect() as c:
        assert reviewed_websites(c, seeded['a']) == set()
        assert not list(c.execute(select(source_policies)))


def test_keyless_search_has_no_credentials_and_stops_at_quota():
    import httpx
    from lead_engine.free_site_search import KeylessSearch, ENDPOINT
    calls=[]
    def handler(request):
        assert str(request.url)==ENDPOINT and request.method=='POST'
        assert 'authorization' not in request.headers
        data=json.loads(request.content)
        if data['method']=='initialize':
            return httpx.Response(200,json={'jsonrpc':'2.0','id':data['id'],'result':{'protocolVersion':'2025-03-26'}},
                                  headers={'Mcp-Session-Id':'synthetic-session'})
        assert request.headers['Mcp-Session-Id']=='synthetic-session'
        if data['method']=='notifications/initialized':return httpx.Response(202)
        assert data['method']=='tools/call' and data['params']['name']=='web_search'
        assert data['params']['arguments']['search_queries'][0]=='Synthetic Industrial Foods Ltd Ireland official company website'
        calls.append(data)
        if len(calls)==2:return httpx.Response(429,json={})
        reply={'jsonrpc':'2.0','id':data['id'],'result':{'structuredContent':{'results':[
            {'url':'https://solocheck.ie/company/fixture','description':'discard'},
            {'url':'https://syntheticbrand.example.org/terms','description':'discard'},
            {'url':'https://syntheticbrand.example.org/contact','description':'discard'},
            {'url':'https://other.example.org/?tracking=1'},
        ]}}}
        return httpx.Response(200,headers={'Content-Type':'text/event-stream'},
                              text='event: message\ndata: '+json.dumps(reply)+'\n\n')
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        locator=KeylessSearch(client=client)
        assert locator.links('Synthetic Industrial Foods Ltd')==[
            'https://syntheticbrand.example.org/terms','https://syntheticbrand.example.org/contact']
        assert locator.links('Synthetic Industrial Foods Ltd')==[]
        assert locator.links('Synthetic Industrial Foods Ltd')==[]
        assert locator.summary()=={'provider':'parallel_keyless_mcp','queries':2,'completed':1,
                                  'failure':'http_429','paid_requests':0}
    assert len(calls)==2


def test_keyless_locator_uses_independently_verified_trading_site(prod_store, seeded):
    store=prod_store
    ident,_=cold_request(store,seeded)
    actual='syntheticbrand.example.org'
    directory='unrelateddirectory.example.org'
    class Locator:
        def links(self,label):
            return ['https://'+directory+'/profile/synthetic', 'https://'+actual+'/terms']
        def summary(self):
            return {'queries':1,'completed':1,'paid_requests':0}
    pages={
        'https://'+directory+'/': b'<html><title>Business Directory</title></html>',
        'https://'+directory+'/profile/synthetic': b'<html><h1>Synthetic Industrial Foods Ltd</h1>Company number: 900001.</html>',
        'https://'+actual+'/': b'<html><title>Synthetic Brand</title><a href="/terms">Terms</a><a href="/contact">Contact</a><p>info@syntheticbrand.example.org</p></html>',
        'https://'+actual+'/terms': b'<html>This website is operated by Synthetic Industrial Foods Ltd. Company registration number: 900001.</html>',
        'https://'+actual+'/contact': CONTACT.replace(SITE.encode(),actual.encode()),
    }
    out=resolve_request(store,ident,approval(max_companies=5,keyless_search=True),
                        fetcher=site_fetcher(pages),locator=Locator())
    assert out['outcomes']=={'verified':1}
    assert out['keyless_search']['paid_requests']==0
    with store.engine.connect() as c:
        assert reviewed_websites(c,seeded['a'])=={actual}
        urls=set(c.execute(select(source_policies.c.url)).scalars())
        assert 'https://'+actual+'/contact' in urls
        assert not any(directory in u for u in urls)
        assert not any(directory in v for v in c.execute(select(claims.c.value_json).where(claims.c.predicate=='site_resolution')).scalars())
    assert run_request(store,ident,fetcher=site_fetcher(pages))['candidate_observations']>=1


def test_keyless_search_requires_explicit_bounded_pilot():
    with pytest.raises(PermissionError):
        approval(keyless_search=True,max_companies=6).validate()
    with pytest.raises(PermissionError):
        approval(keyless_search='true',max_companies=5).validate()


def test_contact_page_address_markup_requires_exact_cro_postal_evidence():
    from lead_engine.site_identity import verify_site, eircode_digest
    root='https://'+SITE
    home=b'<html><title>Synthetic Industrial Foods</title><p>Synthetic Industrial Foods Ltd</p></html>'
    contact=b'<html><section><h3>Our address</h3><ul><li>Factory, Ireland</li><li>F91 X2Y3</li></ul></section></html>'
    pages=[(root+'/',home),(root+'/contact',contact)]
    def check(p):
        return verify_site(p,'Synthetic Industrial Foods Ltd',cro_number='900001',
                           registered_eircode=eircode_digest('F91 X2Y3'))
    assert check(pages)['basis']=='corroborated_address'
    unrelated=contact.replace(b'Our address',b'Customer delivery areas')
    assert check([(root+'/',home),(root+'/contact',unrelated)])['status']=='unverified'


def test_locator_uses_published_www_and_its_own_robots_policy(prod_store, seeded):
    store=prod_store
    ident,_=cold_request(store,seeded)
    root='https://www.'+SITE
    class Locator:
        def links(self,label):return [root+'/']
        def summary(self):return {'queries':1,'completed':1,'paid_requests':0}
    calls=[]
    pages={root+'/':HOME,root+'/robots.txt':b'User-agent: *\nDisallow: /private/\n',
           root+'/contact':CONTACT}
    out=resolve_request(store,ident,approval(max_companies=5,keyless_search=True),
                        fetcher=site_fetcher(pages,calls),locator=Locator())
    assert out['outcomes']=={'verified':1}
    assert calls[0]==root+'/robots.txt'
    assert 'https://'+SITE+'/robots.txt' not in calls


def test_missing_eircode_uses_only_unique_registered_office(prod_store, seeded, tmp_path):
    from lead_engine.ingestion import import_cro
    from lead_engine.site_resolution import registry_identity, prepare_research
    from lead_engine.store import entities
    store=prod_store
    path=tmp_path/'registry-streets.csv'
    path.write_text('company_num,company_name,company_status,nace_v2_code,eircode,company_address_1,company_address_2\n'
        '900001,Synthetic Industrial Foods Ltd,Normal,10.11,,Example Business Park,Example Road\n'
        '900002,Synthetic Packaging Ltd,Normal,10.11,,Shared Industrial Estate,Shared Road\n'
        '900099,Other Registered Company Ltd,Normal,62.01,,Shared Industrial Estate,Shared Road\n',encoding='utf-8')
    import_cro(store,path)
    stats=import_cro(store,path,identity_evidence=True)
    assert stats['site_identity_unique_streets']==1
    assert import_cro(store,path,identity_evidence=True)['replayed']
    with store.engine.connect() as c:
        a=c.execute(select(entities).where(entities.c.id==seeded['a'])).mappings().one()
        b=c.execute(select(entities).where(entities.c.id==seeded['b'])).mappings().one()
        assert registry_identity(c,a)[0]['registered_street']
        assert registry_identity(c,b)[0]['registered_street'] is None
    ident=submit(store,'synthetic-owner',LeadRequest(count=1,request_key='street-proof-1',account_ids=[seeded['a']],only_new=False))
    step(store,'synthetic-owner',ident)
    assert prepare_research(store,ident)['state']=='blocked_no_verified_sites'
    root='https://'+SITE
    home=b'<html><title>Synthetic Industrial Foods</title><p>Synthetic Industrial Foods Ltd</p><a href="/contact">Contact</a></html>'
    contact=b'<html><section><h3>Contact Details:</h3><p>Example Business Park, Example Road</p><p>info@syntheticindustrialfoods.ie</p></section></html>'
    out=resolve_request(store,ident,approval(),fetcher=site_fetcher({root+'/':home,root+'/contact':contact}))
    assert out['outcomes']=={'verified':1}
    with store.engine.connect() as c:
        assert reviewed_websites(c,seeded['a'])=={SITE}
        values=[json.loads(v) for v in c.execute(select(claims.c.value_json).where(claims.c.predicate=='site_resolution')).scalars()]
        assert any(v.get('basis')=='corroborated_unique_street' and v.get('corroborating_claim_ids') for v in values)
    assert prepare_research(store,ident)['state']=='pending'
    assert prepare_research(store,ident)['state']=='pending'


def test_operator_statement_must_match_publisher_host():
    from lead_engine.site_identity import explicit_site_operator
    text='Synthetic Industrial Foods Ltd ("us", "we", or "our") operates the https://www.syntheticindustrialfoods.ie website.'
    assert explicit_site_operator(text,'Synthetic Industrial Foods Ltd','https://syntheticindustrialfoods.ie/privacy')
    assert not explicit_site_operator(text,'Synthetic Industrial Foods Ltd','https://directory.example.org/listing')


def test_company_directory_hosts_are_not_first_party_candidates():
    from lead_engine.free_site_search import candidate_links
    rows=[{'url':'https://companycheck.ie/company/900001'},
          {'url':'https://everycompanyever.ie/company/synthetic'},
          {'url':'https://syntheticindustrialfoods.ie/contact'}]
    assert candidate_links(rows,'Synthetic Industrial Foods Ltd')==['https://syntheticindustrialfoods.ie/contact']
