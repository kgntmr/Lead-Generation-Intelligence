from datetime import timedelta
import io,json,shutil
import pytest
from sqlalchemy import select
from lead_engine.store import claims
from lead_engine.production_store import utcnow
from lead_engine.demand import LeadRequest,submit,step
from lead_engine.contact_queue import register,request_wake,run_request
from lead_engine.contact_review import accept
from lead_engine.contact_export import project_company
from lead_engine.email_intelligence import project,domains
from lead_engine.company_identity import identity_observations
from lead_engine.discovery_scope import reviewed_websites
from lead_engine.document_evidence import documents
from test_contact_v05 import fixture

def manifest(company,sid,url,domain,fields,scope=None):
    result={'company_id':company,'source_id':sid,'url':url,'approved_by':'synthetic reviewer',
        'licence':'fixture','purpose':'professional business contact research',
        'expires_at':(utcnow()+timedelta(days=7)).isoformat(),'allowed_fields':fields,
        'domain':domain,'permission_ref':'synthetic permitted source','version':1}
    if scope is not None:result['scope']=scope
    return result

def html(value):
    return ('<script type="application/ld+json">'+json.dumps(value)+'</script>').encode()

def pending(store,company,predicate):
    with store.engine.connect() as c:
        return c.execute(select(claims.c.id).where(claims.c.predicate==predicate,claims.c.status=='pending',
            (claims.c.subject_id==company)|(claims.c.object_id==company))).scalar_one()

def organization(number='900001'):
    return {'@type':'Organization','name':'Synthetic Foods','legalName':'Synthetic Industrial Foods Ltd',
        'alternateName':'Synthetic Foods','identifier':{'@type':'PropertyValue','propertyID':'CRO','value':number},
        'url':'https://website.example.com/','parentOrganization':{'name':'Synthetic Packaging Ltd',
            'identifier':{'propertyID':'CRO','value':'900002'}}}

def test_new_company_identity_then_mail_domain_then_contact(prod_store,seeded):
    store=prod_store;company=seeded['a']
    with store.engine.begin() as c:
        store.claim(c,company,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},seeded['snap'],'registry',status='observed')
    body=LeadRequest(count=1,request_key='new-company-research',account_ids=[company],only_new=False)
    ident=submit(store,'synthetic-owner',body);step(store,'synthetic-owner',ident);request_wake(store,'synthetic-owner',ident)
    source=manifest(company,'synthetic-identity','https://directory.example.net/companies/synthetic','directory.example.net',['company_identity_discovery'])
    register(store,source)
    doc=[organization(),{'@type':'Person','name':'Synthetic Example','jobTitle':'CFO','worksFor':{'name':'Synthetic Foods'},'email':'synthetic.example@regional.example.net'}]
    r=run_request(store,ident,fetcher=lambda *_:(html(doc),{}))
    assert r['collection_diagnostics']['company_observations']==1 and r['candidate_observations']==0
    with store.engine.connect() as c:
        assert not reviewed_websites(c,company) and not domains(store,c,company)
    accept(store,pending(store,company,'company_identity_observation'),'synthetic reviewer')
    with store.engine.connect() as c:
        assert reviewed_websites(c,company)=={'website.example.com'}
        assert not domains(store,c,company)
        ctx=project(store,c,company,body)['corporate_identity_context']
        assert ctx[0]['relationships'][0]['related_company_id']==seeded['b']
        assert ctx[0]['aliases']==['Synthetic Foods']
    register(store,manifest(company,'synthetic-mail-domain','https://website.example.com/contact','website.example.com',['mail_domain_discovery']))
    r=run_request(store,ident,fetcher=lambda *_:(b'<address>Synthetic Foods <a href="mailto:info@regional.example.net">Company email</a></address>',{}))
    assert r['collection_diagnostics']['company_observations']==2
    accept(store,pending(store,company,'mail_domain'),'synthetic reviewer')
    register(store,manifest(company,'synthetic-final-contact','https://website.example.com/team','regional.example.net',['role','email']))
    person={'@type':'Person','name':'Synthetic Example','givenName':'Synthetic','familyName':'Example','jobTitle':'CFO',
        'worksFor':{'name':'Synthetic Foods'},'email':'synthetic.example@regional.example.net'}
    r=run_request(store,ident,fetcher=lambda *_:(html(person),{}))
    assert r['jobs']=={'completed':3} and r['candidate_observations']==1
    accept(store,pending(store,company,'works_at'),'synthetic reviewer')
    accept(store,pending(store,company,'professional_email_candidate'),'synthetic reviewer')
    with store.engine.connect() as c:
        row=project_company(store,c,company,body,ident)[0]
        assert row['contact_email_address']=='synthetic.example@regional.example.net'
        assert row['company_domain']=='regional.example.net'
        p=project(store,c,company,body)['people'][0]
        assert p['final_enrichment_status']=='OBSERVED_OFFICIAL'
        ev=p['ranked_candidates'][0]['evidence'][0]['research_provenance'][0]
        assert ev['research_run_id']==ident and ev['mode']=='contract_fixture'
        assert ev['extraction_method']=='html_jsonld_visible'
        assert len(list(c.execute(select(documents))))==3

def test_identity_conflict_not_accepted():
    assert not identity_observations(html(organization('900999')),'Synthetic Industrial Foods Ltd','900001')



def test_canonical_conflict_does_not_authorize_website():
    raw=b'<link rel="canonical" href="https://other.example.net/about">'+html(organization())
    result=identity_observations(raw,'Synthetic Industrial Foods Ltd','900001')
    assert result[0][1]['website_domain'] is None
    assert result[0][1]['website_conflict_candidate']=='https://website.example.com/'

def test_redirect_observation_is_not_website_or_mail_domain(prod_store,seeded):
    store=prod_store;company,ident,_,_=fixture(store,seeded)
    register(store,manifest(company,'identity-redirect','https://website.example.com/about','website.example.com',['company_identity_discovery']))
    def fetch(p,_):
        if p['url'].endswith('/about'):
            assert p['record_redirect'] is True
            return None,{'redirect_status':302,'redirect_target':'https://other.example.net/about'}
        return b'<html>No records</html>',{}
    r=run_request(store,ident,fetcher=fetch)
    assert r['jobs']=={'completed':2}
    with store.engine.connect() as c:
        row=c.execute(select(claims).where(claims.c.predicate=='company_redirect_candidate')).mappings().one()
        assert row['status']=='pending'
        assert json.loads(row['value_json'])=={'status':302,'target_url':'https://other.example.net/about'}
        assert not reviewed_websites(c,company)
        assert set(domains(store,c,company))=={'example.org'}
