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
    root=initialize(tmp_path/'experiment',spec,cold)
    assert len(VARIANTS)==11 and len(list(root.glob('cold_*/graph.db')))==11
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
    corpus=tmp_path/'corpus.json';corpus.write_text(json.dumps({'documents':docs}))
    approvals=[approval(cid,'acq-identity','https://example.org/about','example.org',['company_identity_discovery']),
        approval(cid,'acq-domain','https://example.org/contact','example.org',['mail_domain_discovery']),
        approval(cid,'acq-contact','https://example.org/team','example.org',['role','email'])]
    def pending(variant,pred):
        _,s=open_variant(root,'cold',variant)
        with s.engine.connect() as c:ids=c.execute(select(claims.c.id).where(claims.c.predicate==pred,claims.c.status=='pending')).scalars().all()
        s.engine.dispose();return ids
    for v in ('full','without_document_mining'):
        advance(root,'cold',v,corpus,approvals)
        advance(root,'cold',v,corpus,approvals,pending(v,'company_identity_observation'))
        advance(root,'cold',v,corpus,approvals,pending(v,'mail_domain'))
        advance(root,'cold',v,corpus,approvals,pending(v,'works_at')+pending(v,'professional_email_candidate'))
        out=freeze(root,'cold',v)
        assert bool(out['items'][0]['ranked_candidates'])==(v=='full')
        assert out['mode']=='source_replay'
    assert active('document_mining')
    with experiment_without({'document_mining'}):assert not active('document_mining')
    assert active('document_mining')
    with pytest.raises(ValueError):initialize(tmp_path/'contaminated',spec,root/'cold_full'/'graph.db')
