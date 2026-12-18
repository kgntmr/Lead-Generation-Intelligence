"""Company-name searches narrow the selection scan without changing results.

The narrowed scan must select exactly what the unnarrowed scan selects (it
only skips companies candidate() would reject), and a named company must be
reached in one batch however far it sits in id order.
"""
import json,os,random,re,time
from datetime import date,timedelta
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from lead_engine import demand
from lead_engine.demand import LeadRequest,submit,step,status
from lead_engine.store import Store,claims,key
from lead_engine.production_store import utcnow

def registry(store,c,snap,label,native,qualified=False):
    a=store.entity(c,'legal_entity',native,label)
    store.claim(c,a,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},snap,'row '+native,status='observed')
    if qualified:
        today=date.today().isoformat()
        store.claim(c,a,'qualification_evidence',{'country':'IE','sector':'manufacturing','turnover_eur':6000000,'employees_min':40,'employees_max':40,'period_end':today,'headcount_date':today,'scope':'legal_entity','employee_scope':'legal_entity'},snap,'financial '+native,status='accepted')
    return a

def run(store,actor,body,*,narrow=True,monkeypatch=None,limit=1000):
    """Advance a request to the end; returns (status, number of steps)."""
    original=demand.name_words
    if not narrow:demand.name_words=lambda body:[]
    try:
        ident=submit(store,actor,body);steps=0
        while steps<limit:
            step(store,actor,ident);steps+=1
            out=status(store,actor,ident)
            if out['state'] not in {'queued','running'}:return out,steps
        raise AssertionError('selection did not finish')
    finally:demand.name_words=original

def picked(out):
    return ([x['id'] for x in out['qualified']],[x['id'] for x in out['provisional']])

def test_casefold_only_matches_running_python():
    found=''.join(sorted(ch for ch in map(chr,range(0x80,0x110000))
        if not 0xd800<=ord(ch)<0xe000 and re.search('[a-z0-9]',ch.casefold())))
    assert demand.CASEFOLD_ONLY==found

def test_name_words():
    words=lambda q,**kw:demand.name_words(LeadRequest(request_key='synthetic-words',query=q,**kw))
    assert words('Irish Papers')==['papers']
    assert words('Irish businesses')==[] and words('')==[]
    assert words('manufacturing companies in Ireland')==[]
    assert words('wholesale paper',sectors=['manufacturing'])==['paper']
    assert words('Acme Foods Ltd')==['acme','foods','ltd']

@pytest.fixture
def graph(prod_store):
    """Fillers plus tricky name/term placements, in arbitrary id order."""
    s=prod_store
    with s.engine.begin() as c:
        s.source(c,'names','Synthetic','https://example.org',True)
        snap=s.snapshot(c,'names','e'*64)
        for i in range(260):registry(s,c,snap,f'Synthetic Manufacturer {i}',f'names:filler:{i}',qualified=i%7==0)
        ids={}
        ids['label']=registry(s,c,snap,'Irish Papers Limited','names:label')
        ids['label_q']=registry(s,c,snap,'IRISH PAPERS HOLDINGS','names:label-q',qualified=True)
        ids['substring']=registry(s,c,snap,'Paperclip Holdings','names:substring')
        ids['desc']=registry(s,c,snap,'Acme Ltd','names:desc',qualified=True)
        s.claim(c,ids['desc'],'description','Specialist PAPERS converter',snap,'desc',status='accepted')
        ids['event']=registry(s,c,snap,'Beta Ltd','names:event')
        s.claim(c,ids['event'],'business_event','Papers mill expansion',snap,'event',status='accepted')
        ids['tech']=registry(s,c,snap,'Gamma Ltd','names:tech')
        s.claim(c,ids['tech'],'technology','papers-ERP',snap,'tech',status='accepted')
        ids['pending']=registry(s,c,snap,'Delta Ltd','names:pending')
        s.claim(c,ids['pending'],'description','papers',snap,'pending')
        ids['expired']=registry(s,c,snap,'Epsilon Ltd','names:expired')
        s.claim(c,ids['expired'],'description','papers',snap,'expired',status='accepted',valid_to=(utcnow()-timedelta(days=1)).isoformat())
        ids['split']=registry(s,c,snap,'Zeta Irish','names:split')
        s.claim(c,ids['split'],'description','papers and board',snap,'split',status='accepted')
        ids['observed']=registry(s,c,snap,'Eta Ltd','names:observed')
        s.claim(c,ids['observed'],'description','papers',snap,'observed',status='observed')
        ids['sharp']=registry(s,c,snap,'Straße Foods','names:sharp')
        ids['kelvin']=registry(s,c,snap,'\u212aILN Papers','names:kelvin')
        ids['escaped']=registry(s,c,snap,'Omega Ltd','names:escaped')
        cid=s.claim(c,ids['escaped'],'description','Weiße Papier',snap,'escaped',status='accepted')
        # A row written with JSON escapes (ensure_ascii) must still be found.
        c.execute(update(claims).where(claims.c.id==cid).values(value_json=json.dumps('Weiße Papier')))
        ids['ligature']=registry(s,c,snap,'\ufb01ne papers','names:ligature')
    return ids

QUERIES=['Irish Papers','papers','paper','Irish','strasse','weisse','kiln papers','fine papers',
    'manufacturing papers','papers board','Irish businesses','nothing-matches-this','Synthetic Manufacturer 17']

@pytest.mark.parametrize('count',[1,3,30])
def test_narrowed_selection_equals_full_scan(prod_store,graph,monkeypatch,count):
    for n,q in enumerate(QUERIES):
        body=LeadRequest(request_key=f'synthetic-eq-{count}-{n}',query=q,count=count)
        narrowed,_=run(prod_store,'narrow',body)
        full,_=run(prod_store,'full',body,narrow=False,monkeypatch=monkeypatch)
        assert picked(narrowed)==picked(full),q
        assert narrowed['selection_outcome']==full['selection_outcome'],q
    # The fixture covers each placement: found where candidate() finds it.
    body=LeadRequest(request_key=f'synthetic-eq-{count}-check',query='papers',count=30,only_new=False)
    found=set(sum(picked(run(prod_store,'check',body)[0]),[]))
    expected={graph[k] for k in ('label','label_q','desc','event','tech','split','kelvin','ligature')}
    assert found==expected

def test_random_names_and_terms_select_identically(prod_store,monkeypatch):
    rng=random.Random(15)
    vocab=['alpha','Beta','papers','Straße','\ufb01ne','\u212ailn','paperclip','IRISH','board','alp']
    s=prod_store
    with s.engine.begin() as c:
        s.source(c,'rand','Synthetic','https://example.org',True)
        snap=s.snapshot(c,'rand','f'*64)
        for i in range(70):
            a=registry(s,c,snap,' '.join(rng.sample(vocab,2))+f' {i}',f'rand:{i}',qualified=rng.random()<.3)
            if rng.random()<.6:
                s.claim(c,a,rng.choice(['description','technology','business_event']),' '.join(rng.sample(vocab,2)),snap,f'term {i}',
                    status=rng.choice(['observed','accepted','pending']))
    words=['alpha','beta','papers','strasse','fine','kiln','irish','board','alp','paper']
    for n in range(16):
        q=' '.join(rng.sample(words,rng.choice([1,2])))
        body=LeadRequest(request_key=f'synthetic-rand-{n}',query=q,count=rng.choice([1,5,40]))
        narrowed,_=run(s,'narrow',body)
        full,_=run(s,'full',body,narrow=False,monkeypatch=monkeypatch)
        assert picked(narrowed)==picked(full),q

def test_named_company_beyond_first_batch_finishes_in_one_step(prod_store,graph,monkeypatch):
    # A provisional-only company: the full scan cannot stop early on a
    # qualified match, so it must read every batch (274 rows > BATCH).
    body=LeadRequest(request_key='synthetic-one-step',query='Paperclip Holdings',count=1)
    out,steps=run(prod_store,'narrow',body)
    assert steps==1 and out['state']=='completed'
    assert picked(out)==([],[graph['substring']])
    full,full_steps=run(prod_store,'full',body,narrow=False,monkeypatch=monkeypatch)
    assert full_steps>1 and picked(full)==picked(out)
    # Generic briefs are unchanged: no narrowing.
    assert demand.name_words(LeadRequest(request_key='synthetic-generic',query='Irish businesses'))==[]

# ---- Step 3: refusals reach Komova with their own, account-scoped reason ----

def test_mcp_refusals_carry_reason_and_server_errors_stay_generic(prod_store,seeded,monkeypatch):
    from lead_engine.api import create_app
    from lead_engine.komova_auth import Config,ORIGIN,UPSTREAM
    monkeypatch.setenv('KW_MCP_ENABLED','1');monkeypatch.setenv('KW_KOMOVA_CHAT_MCP_ENABLED','1')
    monkeypatch.delenv('KW_RESEARCH_WAKE_SECRET',raising=False)
    profiles={'kli1_'+'A'*40:{'id':'admin-a','role':'admin','audience':'lead-intelligence-mcp','mustChangePassword':False},
        'kli1_'+'B'*40:{'id':'member-b','role':'member','audience':'lead-intelligence-mcp','mustChangePassword':False}}
    def upstream(req):
        if str(req.url)!=UPSTREAM+'/auth/lead-mcp/me':return httpx.Response(401)
        p=profiles.get(req.headers.get('authorization','')[7:])
        return httpx.Response(200,json=p) if p else httpx.Response(401)
    app=create_app(prod_store,komova_config=Config(frozenset(),'managed_roles',frozenset({'member'})),
        komova_client=httpx.Client(transport=httpx.MockTransport(upstream)),contact_reader=prod_store)
    admin,member=profiles
    with TestClient(app,base_url=ORIGIN) as client:
        def call(token,tool,args):
            r=client.post('/mcp',headers={'Authorization':'Bearer '+token},json={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':tool,'arguments':args}})
            assert r.status_code==200
            return r.json()['result']
        text=lambda r:r['content'][0]['text']
        with prod_store.engine.begin() as c:registry(prod_store,c,seeded['snap'],'Synthetic Refusal Manufacturing Ltd','refusal:1')
        first=call(member,'generate_leads',{'request_key':'synthetic-refusal-01','count':1})
        assert not first['isError'];mine=json.loads(text(first))['id']
        r=call(member,'generate_leads',{'request_key':'synthetic-refusal-01','count':2})
        assert r['isError'] and text(r)=='Request refused (409): Request key already used with different parameters'
        # Selection not finished.
        with prod_store.engine.begin() as c:c.execute(update(demand.requests).where(demand.requests.c.id==mine).values(state='running'))
        r=call(member,'start_research',{'request_id':mine})
        assert r['isError'] and text(r)=='Request refused (409): Finish company selection first'
        # Three running requests of this account.
        for n in (2,3):submit(prod_store,'komova:member-b',LeadRequest(request_key=f'synthetic-refusal-0{n}'))
        r=call(member,'generate_leads',{'request_key':'synthetic-refusal-04','count':1})
        assert r['isError'] and text(r)=='Request refused (409): Finish or cancel an existing request'
        # Another account's request reads exactly like a missing one.
        other=call(admin,'lead_status',{'request_id':mine})
        missing=call(admin,'lead_status',{'request_id':'lead_request:'+'0'*32})
        assert other['isError'] and text(other)==text(missing)=='Request refused (404): Request unavailable'
        assert 'member' not in text(other) and mine not in text(other)
        # A server-side failure (5xx) stays generic.
        with prod_store.engine.begin() as c:c.execute(update(demand.requests).where(demand.requests.c.id==mine).values(state='completed'))
        r=call(member,'start_research',{'request_id':mine})
        assert r['isError'] and text(r)=='Operation unavailable (503). Check request ownership, permissions and worker configuration.'

def test_rest_admission_reasons(app,auth,prod_store):
    client=TestClient(app);h={'Authorization':'Bearer '+auth['token']()}
    assert client.post('/v1/lead-requests',json={'request_key':'synthetic-rest-01'},headers=h).status_code==202
    r=client.post('/v1/lead-requests',json={'request_key':'synthetic-rest-01','count':5},headers=h)
    assert r.status_code==409 and r.json()['detail']=='Request key already used with different parameters'
    assert demand.SUBMIT_REFUSALS=={'Request key already used with different parameters',
        'Finish or cancel an existing request','Shared request capacity reached'}

# ---- Representative performance: ~136,000 companies (production corpus size) ----

COMPANIES=136_000
WORDS=['Atlantic','Celtic','Shannon','Liffey','Western','Midland','Harbour','Valley','Summit','Granite',
    'Emerald','Coastal','Northern','Southern','Eastern','Premier','Allied','United','Pioneer','Heritage']
KINDS=['Engineering','Foods','Plastics','Metals','Timber','Print','Packaging','Logistics','Textiles','Chemicals']

def build_corpus(store):
    """CRO-shaped register: every company has a registry observation (one
    third manufacturing, one third other activity, one third unknown), some
    descriptions, 300 'papers' companies spread through id order and one
    named target placed after the 25,000-row scan cap."""
    from lead_engine.bulk import Batch
    rng=random.Random(136)
    with store.engine.begin() as c:
        store.source(c,'perf-cro','Synthetic register','https://example.org',True)
        snap=store.snapshot(c,'perf-cro','c'*64)
    with store.engine.begin() as c:
        b=Batch(c,snap,limit=5000);today=date.today().isoformat()
        papers=set(rng.sample(range(COMPANIES),300))
        for i in range(COMPANIES):
            label=f'{rng.choice(WORDS)} {"Papers" if i in papers else rng.choice(KINDS)} {i} Limited'
            a=b.entity('legal_entity',f'perf:{i}',label)
            kind=i%3
            value={'status':'Normal','sector_candidate':'manufacturing','nace_rev2':'1712'} if kind==0 else \
                {'status':'Normal','sector_candidate':None,'nace_rev2':'4711'} if kind==1 else {'status':'Normal','sector_candidate':None,'nace_rev2':''}
            b.claim(a,'registry_observation',value,f'CSV row {i}')
            if i%5==0:b.claim(a,'description',f'{rng.choice(KINDS)} business in {rng.choice(WORDS)}',f'desc {i}')
        # Named target: an id sorting after almost every company.
        n=0
        while not key('legal_entity',f'perf:target:{n}').startswith('legal_entity:ff'):n+=1
        target=b.entity('legal_entity',f'perf:target:{n}','Irish Papers Limited')
        b.claim(target,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing','nace_rev2':'1712'},'CSV row target')
        b.flush()
    return target

def perf_run(store,monkeypatch,label):
    start=time.perf_counter();target=build_corpus(store);built=time.perf_counter()-start
    named=LeadRequest(request_key='synthetic-perf-named',query='Irish Papers',count=1)
    t=time.perf_counter();new,new_steps=run(store,'perf-new',named);new_s=time.perf_counter()-t
    t=time.perf_counter();old,old_steps=run(store,'perf-old',named,narrow=False,monkeypatch=monkeypatch);old_s=time.perf_counter()-t
    assert new['state']=='completed' and new_steps==1
    assert target in sum(picked(new),[])
    # Before: the scan stops at the cap without reaching the named company.
    assert old['scanned']>=demand.MAX_SCANNED and target not in sum(picked(old),[])
    keyword=LeadRequest(request_key='synthetic-perf-keyword',query='papers',count=25)
    t=time.perf_counter();kn,kn_steps=run(store,'perf-kw-new',keyword);kn_s=time.perf_counter()-t
    t=time.perf_counter();ko,ko_steps=run(store,'perf-kw-old',keyword,narrow=False,monkeypatch=monkeypatch);ko_s=time.perf_counter()-t
    # The full scan reached the first 25 matches inside its cap, so both
    # select exactly the same companies.
    assert picked(kn)==picked(ko) and len(picked(kn)[1])==25
    generic=LeadRequest(request_key='synthetic-perf-generic',query='Irish businesses',count=5)
    t=time.perf_counter();step(store,'perf-generic',submit(store,'perf-generic',generic));gen_s=time.perf_counter()-t
    print(f'PERF name-search db={label} companies={COMPANIES+1} build_s={built:.1f} '
        f'named_new_steps={new_steps} named_new_s={new_s:.2f} named_old_steps={old_steps} named_old_s={old_s:.1f} named_old_found=False '
        f'keyword_new_steps={kn_steps} keyword_new_s={kn_s:.2f} keyword_old_steps={ko_steps} keyword_old_s={ko_s:.1f} generic_step_s={gen_s:.2f}')
    assert new_s<30 and kn_s<60

@pytest.mark.perf
def test_name_search_performance_136k_sqlite(prod_store,monkeypatch):
    perf_run(prod_store,monkeypatch,'sqlite')

@pytest.mark.perf
def test_name_search_performance_136k_postgres(monkeypatch):
    """Run against an empty, migrated PostgreSQL database (not shared with
    the postgres CI job): KW_PERF_POSTGRES_URL."""
    url=os.environ.get('KW_PERF_POSTGRES_URL')
    if not url:pytest.skip('KW_PERF_POSTGRES_URL not set')
    from alembic import command
    from alembic.config import Config
    monkeypatch.setenv('KW_DATABASE_URL',url);command.upgrade(Config('alembic.ini'),'head')
    store=Store(url,create_schema=False)
    try:perf_run(store,monkeypatch,'postgresql')
    finally:store.engine.dispose()
