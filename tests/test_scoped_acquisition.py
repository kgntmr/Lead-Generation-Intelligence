import json,hashlib
from datetime import date,timedelta
from sqlalchemy import select
import pytest
from lead_engine.domain_context import parse,eligible,patterns
from lead_engine.contact_documents import parse_visible,parse_text_records
from lead_engine.contact_pages import extract_domain_observations
from lead_engine.email_intelligence import project
from lead_engine.store import claims,Store
from lead_engine.contact_queue import run_request,register
from lead_engine.contact_review import accept
from lead_engine.research_controls import experiment_without,active
from test_contact_v05 import fixture
from test_email_intelligence import add
from test_corporate_identity_provenance import manifest as approval
from lead_engine.acquisition_experiments import initialize,advance,freeze,VARIANTS,open_variant

def domain(value,ref):
    return {**parse(value),'evidence':{'claim_id':ref}}

def test_historical_and_regional_domains_not_assumed():
    rows=[domain({'domain':'regional.example.net','region':'IE'},'regional'),
          domain('example.org','global'),domain({'domain':'old.example.com','valid_to':'2020-01-01'},'old'),
          domain('old.example.com','unqualified_current')]
    assert set(eligible(rows,{'region':'ie'}))=={'regional.example.net','example.org'}
    assert set(eligible(rows,{'region':'uk'}))=={'example.org'}
    assert set(eligible(rows,{}))=={'example.org'}
    rows.append(domain({'domain':'old.example.com','valid_from':'2021-01-01'},'new'))
    assert 'old.example.com' in eligible(rows,{})
    with pytest.raises(ValueError):parse({'domain':'example.org','valid_from':'2022-01-01','valid_to':'2021-01-01'})

def test_scope_specific_company_patterns_never_pool():
    rows=[]
    for i,(first,last,unit) in enumerate([('Jane','Sample','finance'),('John','Tester','finance'),('Alice','Walker','sales'),('Peter','Example','sales')]):
        local=first.lower()+'.'+last.lower() if unit=='finance' else first[0].lower()+last.lower()
        rows.append(dict(person_id=str(i),first=first,last=last,email=local+'@example.org',claim_id='claim'+str(i),role_id='role'+str(i),origin_family='publisher'+str(i),snapshot_hash=str(i),observed_at='2026-01-01',business_unit=unit,region='ie'))
    assert [p['pattern'] for p in patterns(rows,'example.org',target={'business_unit':'Finance','region':'IE'})]==['first.last']
    assert [p['pattern'] for p in patterns(rows,'example.org',target={'business_unit':'Sales','region':'IE'})]==['flast']
    assert patterns(rows,'example.org',target={})==[]

def test_explicit_narrative_does_not_borrow_email():
    company='Synthetic Industrial Foods Ltd'
    raw=('<p>Alice Example is CFO of '+company+'. Email: alice@example.org.</p>'
         '<p>Peter Example is CFO of '+company+'.</p>'
         '<p>email: someone@example.org</p>'
         '<p>John Example was CFO of '+company+'. Email: former@example.org.</p>').encode()
    records=parse_visible(raw,'example.org',company,['finance.cfo'])
    by_name={r['name']:r for r in records}
    assert by_name['Alice Example']['email']=='alice@example.org'
    assert by_name['Peter Example']['email'] is None
    assert 'John Example' not in by_name
    text='Name: Alice Example\nTitle: CFO\nCompany: '+company+'\nDepartment: Finance\nRegion: IE\nWork email: alice@example.org'
    records=parse_text_records([('page 1',text)],'example.org',company,['finance.cfo'],'equivalent',())
    assert records[0]['business_unit']=='finance' and records[0]['region']=='ie'
    assert records[0]['email']=='alice@example.org'

def test_regional_domain_extracted_as_scoped_proposal():
    data={'@type':'Organization','name':'Synthetic Industrial Foods Ltd','email':'info@example.org',
          'department':{'name':'Finance','contactPoint':{'email':'finance@regional.example.net','areaServed':{'name':'IE'},'validThrough':'2025-01-01'}}}
    raw=('<script type="application/ld+json">'+json.dumps(data)+'</script>').encode()
    records=extract_domain_observations(raw,data['name'])
    val=next(v for p,v,loc in records if isinstance(v,dict))
    assert val['region']=='ie' and val['business_unit']=='finance'
    assert parse(val)['temporal_status']=='historical'

def test_independent_stage_budgets(prod_store,seeded):
    store=prod_store;cid,rid,_,body=fixture(store,seeded)
    for i in range(2):
        register(store,approval(cid,'identity-extra-'+str(i),'https://registry'+str(i)+'.example.net/about','registry'+str(i)+'.example.net',['company_identity_discovery']))
    register(store,approval(cid,'contact-extra','https://example.org/management','example.org',['role','email']))
    out=run_request(store,rid,fetcher=lambda *_:(b'<html>No records</html>',{}))
    assert out['jobs']=={'completed':4}

def test_replay_isolation_and_real_document_ablation(tmp_path):
    cold=tmp_path/'cold.db';store=Store('sqlite:///'+str(cold))
    with store.engine.begin() as c:
        store.source(c,'registry','Synthetic Registry','https://registry.example.org',True)
        snap=store.snapshot(c,'registry','f'*64)
        cid=store.entity(c,'legal_entity','CRO:900001','Synthetic Industrial Foods Ltd')
        store.claim(c,cid,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},snap,'synthetic registry',status='observed')
    store.engine.dispose()
    spec={'cohort':'synthetic','items':[{'id':'one','company_id':cid,'professional_name':'Alice Example','title_ids':['finance.cfo']}],'max_jobs_per_wake':10,'max_rounds':4}
    from lead_engine.acquisition_experiments import copy_seed
    warm=tmp_path/'warm.db';copy_seed(cold,warm)
    warm_store=Store('sqlite:///'+str(warm),create_schema=False)
    with warm_store.engine.begin() as c:
        warm_store.claim(c,cid,'mail_domain','example.org',snap,'synthetic reviewed mail domain',status='accepted')
    warm_store.engine.dispose()
    root=initialize(tmp_path/'experiment',spec,cold,warm_seed=warm)
    assert len(VARIANTS)==11 and len(list(root.glob('*/graph.db')))==22
    # A company-only corpus with a registered identity, mail domain and
    # explicit narrative contact. Review each round separately.
    org={'@type':'Organization','name':'Synthetic Industrial Foods Ltd','identifier':{'propertyID':'CRO','value':'900001'},'url':'https://example.org/'}
    pages={'https://example.org/about':('<script type="application/ld+json">'+json.dumps(org)+'</script>').encode(),
           'https://example.org/contact':b'<address>Synthetic Industrial Foods Ltd <a href="mailto:info@example.org">Company email</a></address>',
           'https://example.org/team':b'<p>Alice Example is CFO of Synthetic Industrial Foods Ltd. Email: alice@example.org.</p>'}
    docs=[]
    for i,(url,data) in enumerate(pages.items()):
        p=tmp_path/('doc'+str(i)+'.html');p.write_bytes(data)
        docs.append({'url':url,'file':p.name,'sha256':hashlib.sha256(data).hexdigest()})
    corpus=tmp_path/'corpus.json';corpus.write_text(json.dumps({'documents':docs,'dns_responses':{'example.org':'mx'}}))
    approvals=[approval(cid,'acq-identity','https://example.org/about','example.org',['company_identity_discovery']),
        approval(cid,'acq-domain','https://example.org/contact','example.org',['mail_domain_discovery']),
        approval(cid,'acq-contact','https://example.org/team','example.org',['role','email'])]
    def pending(mode,variant,pred):
        _,s=open_variant(root,mode,variant)
        with s.engine.connect() as c:ids=c.execute(select(claims.c.id).where(claims.c.predicate==pred,claims.c.status=='pending')).scalars().all()
        s.engine.dispose();return ids
    for mode in ('cold','warm'):
        for v in VARIANTS:
            advance(root,mode,v,corpus,approvals)
            advance(root,mode,v,corpus,approvals,pending(mode,v,'company_identity_observation'))
            advance(root,mode,v,corpus,approvals,pending(mode,v,'mail_domain'))
            advance(root,mode,v,corpus,approvals,pending(mode,v,'works_at')+pending(mode,v,'professional_email_candidate'))
            out=freeze(root,mode,v)
            if mode=='cold':assert bool(out['items'][0]['ranked_candidates'])==(v not in {'without_document_mining','without_domain_resolution'})
            if v=='full':assert out['items'][0]['ranked_candidates'][0]['domain_validation']['mode']=='fixture'
            if v=='without_domain_validation':assert out['items'][0]['ranked_candidates'][0]['domain_validation']['status']=='NOT_CHECKED'
            assert out['mode']=='source_replay'
    from lead_engine.acquisition_report import compare
    truth=tmp_path/'truth.json'
    truth.write_text(json.dumps({'cohort':'synthetic','items':[{'id':'one','independently_established_current_emails':['alice@example.org']}]}))
    report=compare(root,truth)
    assert report['execution_mode']=='source_replay'
    assert len(report['conditions']['cold']['marginal_effects'])==9
    assert report['conditions']['cold']['marginal_effects']['document_mining']['candidate_coverage']['difference_percentage_points']==100
    assert report['conditions']['cold']['variants']['full']['mean_duration_seconds']>=0
    assert report['conditions']['cold']['variants']['full']['mean_cost_cents']==0
    assert len(report['conditions']['warm']['marginal_effects'])==9
    assert report['warm_vs_cold_full'] is not None
    assert report['conditions']['warm']['variants']['full']['mean_cost_cents']==0
    print('SYNTHETIC_ACQUISITION_MATRIX '+json.dumps(report,sort_keys=True))
    changed=root/'cold_full'/'round-01.json'
    changed.write_text(changed.read_text()+' ')
    with pytest.raises(ValueError,match='Round receipts'):compare(root,truth)
    assert active('document_mining')
    with experiment_without({'document_mining'}):assert not active('document_mining')
    assert active('document_mining')
    with pytest.raises(ValueError):initialize(tmp_path/'contaminated',spec,root/'cold_full'/'graph.db')


def test_public_document_formats_and_migration():
    import io,zipfile
    from xml.sax.saxutils import escape
    from lead_engine.public_document import W,A,P,office_blocks
    company='Synthetic Industrial Foods Ltd'
    narrative='Alice Example is CFO of '+company+'. Email: alice@example.org.'
    def package(path,xml):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:
            z.writestr('[Content_Types].xml','<Types/>')
            z.writestr(path,xml)
        return b.getvalue()
    doc=package('word/document.xml',f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>{escape(narrative)}</w:t></w:r></w:p></w:body></w:document>')
    slides=package('ppt/slides/slide1.xml',f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree><p:sp><a:p><a:r><a:t>{escape(narrative)}</a:t></a:r></a:p></p:sp></p:spTree></p:cSld></p:sld>')
    csv=('name,title,company,work_email,business_unit,region\nAlice Example,CFO,'+company+',alice@example.org,Finance,IE\n').encode()
    for raw in (doc,slides,csv,narrative.encode()):
        rows=parse_visible(raw,'example.org',company,['finance.cfo'])
        assert len(rows)==1 and rows[0]['email']=='alice@example.org'
    malicious=package('word/document.xml','<!DOCTYPE x [<!ENTITY x "bad">]><x>&x;</x>')
    with pytest.raises(ValueError):office_blocks(malicious)
    migration=company+' has changed its email domain from old.example.org to new.example.org effective 2024-01-01.'
    obs=extract_domain_observations(migration.encode(),company)
    assert len(obs)==2 and parse(obs[0][1])['temporal_status']=='historical'
    assert obs[1][1]['valid_from']=='2024-01-01'
    assert not extract_domain_observations(migration.replace(company,'Another Ltd').encode(),company)

def test_deferred_source_does_not_run_before_review(prod_store,seeded):
    store=prod_store;cid,rid,_,body=fixture(store,seeded)
    source=approval(cid,'deferred-contact','https://unreviewed.example.net/team','regional.example.net',['role','email'])
    with pytest.raises(PermissionError):register(store,source)
    register(store,source,defer_prerequisites=True)
    fetched=[]
    def fetch(p,_):
        fetched.append(p['url'])
        return b'<html>No records</html>',{}
    run_request(store,rid,fetcher=fetch)
    assert source['url'] not in fetched
    with store.engine.begin() as c:
        store.claim(c,cid,'mail_domain','regional.example.net',seeded['snap'],'reviewed mail domain',status='accepted')
    run_request(store,rid,fetcher=fetch)
    assert source['url'] not in fetched # publisher identity still missing
    with store.engine.begin() as c:
        store.claim(c,cid,'website_domain','unreviewed.example.net',seeded['snap'],'reviewed official website',status='accepted')
    run_request(store,rid,fetcher=fetch)
    assert fetched.count(source['url'])==1

def test_global_retirement_blocks_scoped_current():
    rows=[domain({'domain':'example.org','valid_to':'2024-01-01'},'old'),
          domain({'domain':'example.org','region':'IE'},'regional')]
    assert not eligible(rows,{'region':'IE'})
    assert not eligible(rows)
    rows.append(domain({'domain':'example.org','region':'IE','valid_from':'2024-02-01'},'renewed'))
    assert 'example.org' in eligible(rows,{'region':'IE'})


def test_warm_graph_reuse_isolation_and_live_protocol_gate(tmp_path,monkeypatch):
    from lead_engine.acquisition_experiments import live_protocol,copy_seed
    from lead_engine.publisher_discovery import Approval
    from lead_engine.reverse_publisher_discovery import ReverseApproval
    from lead_engine.production_store import utcnow
    cold=tmp_path/'cold-seed.db'
    s=Store('sqlite:///'+str(cold))
    with s.engine.begin() as c:
        s.source(c,'registry','Synthetic Registry','https://registry.example.org',True)
        snap=s.snapshot(c,'registry','e'*64)
        cid=s.entity(c,'legal_entity','CRO:900001','Synthetic Industrial Foods Ltd')
        s.claim(c,cid,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},snap,'synthetic registry',status='observed')
    s.engine.dispose()
    warm=tmp_path/'warm-seed.db';copy_seed(cold,warm)
    s=Store('sqlite:///'+str(warm),create_schema=False)
    with s.engine.begin() as c:
        s.claim(c,cid,'mail_domain','example.org',snap,'synthetic reviewed mail domain',status='accepted')
    s.engine.dispose()
    spec={'cohort':'synthetic-warm','items':[{'id':'one','company_id':cid,'professional_name':'Alice Example','title_ids':['finance.cfo']}],'max_jobs_per_wake':10,'max_rounds':4}
    root=initialize(tmp_path/'matrix',spec,cold,warm_seed=warm)
    assert len(list(root.glob('*/graph.db')))==22
    def domains_in(mode,variant):
        _,db=open_variant(root,mode,variant)
        with db.engine.connect() as c:
            found=c.execute(select(claims.c.value_json).where(claims.c.predicate=='mail_domain')).scalars().all()
        db.engine.dispose();return found
    for v in VARIANTS:
        assert not domains_in('cold',v)
        assert bool(domains_in('warm',v))==(v!='without_graph_reuse')
    _,db=open_variant(root,'warm','full')
    with db.engine.begin() as c:
        c.execute(claims.delete().where(claims.c.predicate=='mail_domain'))
    db.engine.dispose()
    assert domains_in('warm','baseline_observed_only')
    assert not domains_in('warm','full')
    # Missing live capabilities must not produce a live success receipt.
    monkeypatch.setenv('KW_LIVE_ACQUISITION_EXPERIMENT_APPROVED','1')
    monkeypatch.setenv('KW_CONTACT_PROCESSING_APPROVED','1')
    monkeypatch.setenv('KW_EMAIL_INTELLIGENCE_ENABLED','1')
    monkeypatch.delenv('KW_PUBLISHER_SEARCH_APPROVAL',raising=False)
    monkeypatch.delenv('KW_REVERSE_EMAIL_SEARCH_APPROVAL',raising=False)
    config=tmp_path/'live.json';config.write_text('{"mode":"live_acquisition"}')
    with pytest.raises(PermissionError,match='approved publisher search'):
        advance(root,'cold','full',config,[],live=True)
    assert not list((root/'cold_full').glob('round-*.json'))
    approval=Approval('brave','fixture-reviewer','fixture permission',(utcnow()+timedelta(days=7)).isoformat(),10,5,True,True)
    monkeypatch.setattr(Approval,'from_env',classmethod(lambda cls:approval))
    monkeypatch.setattr(ReverseApproval,'from_env',classmethod(lambda cls:ReverseApproval(approval,'fixture separate review',2)))
    monkeypatch.setenv('KW_EMAIL_DNS_ENABLED','0')
    with pytest.raises(PermissionError,match='domain validation'):live_protocol()
    monkeypatch.setenv('KW_EMAIL_DNS_ENABLED','1')
    monkeypatch.setenv('KW_EMAIL_CANDIDATE_LIMIT','2')
    _,_,first=live_protocol()
    monkeypatch.setenv('KW_EMAIL_CANDIDATE_LIMIT','3')
    _,_,second=live_protocol()
    assert first!=second and len(first)==len(second)==64
