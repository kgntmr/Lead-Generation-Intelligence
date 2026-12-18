import os,threading
from datetime import timedelta
import pytest
from sqlalchemy import event,select,text
from sqlalchemy.exc import DBAPIError
from pathlib import Path
from alembic import command
from alembic.config import Config
from lead_engine.store import Store,claims
from lead_engine.demand import LeadRequest,submit,step
from lead_engine.contact_queue import register,request_wake,run_request
from lead_engine.production_store import utcnow
from lead_engine.contact_export import project_company
from lead_engine.contact_review import accept
from test_contact_v05 import source_html

@pytest.mark.postgres
def test_actual_contact_runtime_roles(monkeypatch,tmp_path):
    url=os.environ.get('KW_TEST_POSTGRES_URL')
    if not url:
        if os.environ.get('KW_REQUIRE_POSTGRES')=='1':pytest.fail('PostgreSQL required')
        pytest.skip('PostgreSQL unavailable')
    monkeypatch.setenv('KW_DATABASE_URL',url);command.upgrade(Config('alembic.ini'),'head')
    admin=Store(url,create_schema=False)
    with admin.engine.begin() as c:
        admin.source(c,'contact-pg-domain','Synthetic','https://example.org',True)
        snap=admin.snapshot(c,'contact-pg-domain','d'*64)
        company=admin.entity(c,'legal_entity','contact-pg:company','Synthetic Industrial Foods Ltd')
        admin.claim(c,company,'mail_domain','example.org',snap,'domain',status='accepted')
        admin.claim(c,company,'registry_observation',{'status':'Normal','sector_candidate':'manufacturing'},snap,'registry',status='observed')
        c.exec_driver_sql(Path('deploy/roles.sql').read_text())
    monkeypatch.setenv('KW_ROLE_INDEX','1')
    register(admin,{'company_id':company,'source_id':'contact-pg-page','scope':{'publisher_kind':'first_party','paths':['/team'],'max_documents':1},'url':'https://example.org/team','approved_by':'synthetic','licence':'fixture','purpose':'professional business contact research','expires_at':(utcnow()+timedelta(days=7)).isoformat(),'allowed_fields':['role','profile','email','phone'],'domain':'example.org','permission_ref':'synthetic source approval','version':1})
    register(admin,{'company_id':company,'source_id':'contact-pg-publisher','url':'https://industry.example.net/news','approved_by':'synthetic','licence':'fixture','purpose':'professional business contact research','expires_at':(utcnow()+timedelta(days=7)).isoformat(),'allowed_fields':['role'],'domain':'example.org','permission_ref':'synthetic independent publisher approval','version':1,'scope':{'publisher_kind':'third_party','paths':['/news'],'max_documents':1}})
    monkeypatch.setenv('KW_COLLECTION_PARALLELISM','2')
    def runtime(role):
        s=Store(url,create_schema=False)
        @event.listens_for(s.engine,'connect')
        def assume(dbapi,_):
            dbapi.execute('SET ROLE '+role);dbapi.commit()
        return s
    api=runtime('kw_api');worker=runtime('kw_contact_worker');reviewer=runtime('kw_contact_reviewer');reader=runtime('kw_contact_reader')
    body=LeadRequest(count=1,request_key='synthetic-pg-contacts',only_new=False,account_ids=[company])
    ident=submit(api,'pg-contact-owner',body);step(api,'pg-contact-owner',ident);request_wake(api,'pg-contact-owner',ident)
    barrier=threading.Barrier(2,timeout=10)
    def parallel_fetch(policy,_):
        url=policy['url']
        if url in {'https://example.org/team','https://industry.example.net/robots.txt'}:barrier.wait()
        if url.endswith('/robots.txt'):return b'User-agent: *\nDisallow:\n',{}
        return (source_html()+b'<h1>Leadership team</h1><a href="/cdn-cgi/l/email-protection">protected</a>' if url.endswith('/team') else b'<html>No records</html>'),{}
    research=run_request(worker,ident,fetcher=parallel_fetch)
    assert research['candidate_observations']==1 and research['jobs']=={'completed':2}
    assert research['documents_researched']==2
    with worker.engine.begin() as c:
        pending=list(c.execute(select(claims).where(claims.c.object_id==company,claims.c.status=='pending')).mappings())
        assert len(pending)==4
        from lead_engine.role_index import remembered
        from lead_engine.production_store import jobs
        from lead_engine.document_evidence import documents
        job=c.execute(select(jobs).join(documents,documents.c.job_id==jobs.c.id).where(
            documents.c.request_id==ident,documents.c.source_category=='first_party')).mappings().one()
        assert remembered(c,job,company,'contract_fixture',['finance.cfo'])==['https://example.org/team']
        with pytest.raises(DBAPIError),c.begin_nested():
            c.execute(text("UPDATE claims SET status='accepted' WHERE id=:id"),{'id':pending[0]['id']})
    with reader.engine.connect() as c:
        from lead_engine.document_evidence import protected_email_seen
        assert protected_email_seen(c,company,ident)
        assert not protected_email_seen(c,company,'other-request')
        projected=project_company(reader,c,company,body,ident)[0]
        assert projected['contact_display_name']==''
        assert projected['contact_email_address_status']=='obfuscated_on_site'
    for field in ('works_at','professional_profile','professional_email_candidate','professional_phone'):
        accept(reviewer,next(x['id'] for x in pending if x['predicate']==field),'synthetic-reviewer')
    with reader.engine.begin() as c:
        row=project_company(reader,c,company,body,ident)[0]
        assert row['contact_email_address']=='synthetic.contact@example.org'
        assert row['contact_phone_number']=='+35312345678'
        with pytest.raises(DBAPIError),c.begin_nested():c.execute(text('SELECT * FROM verification_requests'))
    with api.engine.connect() as c:assert not c.execute(select(claims).where(claims.c.object_id==company,claims.c.predicate=='works_at')).first()
    # Run the opt-in workflow under actual worker/reader grants. The API can
    # read progress, but cannot select private research candidates.
    from test_komova_title_research import configure,profiles
    from lead_engine import title_research
    configure(monkeypatch,tmp_path)
    v2=LeadRequest(count=1,request_key='synthetic-pg-v2',only_new=False,account_ids=[company],
                   identity_v2=True,title_ids=['finance.controller'])
    rid=submit(api,'pg-contact-owner',v2)
    step(api,'pg-contact-owner',rid)
    request_wake(api,'pg-contact-owner',rid)
    def title_page(policy,_):
        if policy['url'].endswith('/robots.txt'):
            return b'User-agent: *\nDisallow:\n',{}
        return b'<h3>Ann Smith</h3><p>Financial Controller</p>',{}
    run_request(worker,rid,fetcher=title_page,identity_fetch=lambda *_:profiles())
    with api.engine.connect() as c:
        assert title_research.progress(c,rid)['state']=='completed'
        with pytest.raises(DBAPIError),c.begin_nested():
            c.execute(select(title_research.runs.c.payload))
    # lead_status reads, under the actual API role, including the corpus
    # import receipt (runs.finished_at only).
    from lead_engine.store import runs
    from lead_engine import demand,contact_queue
    with admin.engine.begin() as c:
        c.execute(runs.insert().values(id='pg-cro-run',source_id='contact-pg-domain',snapshot_id=snap,
            started_at=utcnow().isoformat(),finished_at=utcnow().isoformat(),result_json='{}'))
    status=demand.status(api,'pg-contact-owner',rid)
    assert status['state']=='completed' and status['corpus']['import_runs']==1
    assert status['corpus']['state']=='seeded' and status['corpus']['last_import_at']
    assert contact_queue.state(api,rid)['title_research']['state']=='completed'
    with api.engine.connect() as c,pytest.raises(DBAPIError):
        c.execute(select(runs.c.result_json))
    # Company-name search narrows the scan under the API role (PostgreSQL
    # regex and LIKE pre-filter); candidate() still decides.
    for query,expected in (('Industrial Foods',[company]),('Nonexistent Widgets',[])):
        named=LeadRequest(count=1,request_key='synthetic-pg-named-'+query.split()[0].lower(),query=query,only_new=False)
        nid=submit(api,'pg-named-owner',named);step(api,'pg-named-owner',nid)
        out=demand.status(api,'pg-named-owner',nid)
        assert out['state']=='completed' and [x['id'] for x in out['qualified']+out['provisional']]==expected
    assert title_research.projected(reader,rid,[company])[0]['name']=='Ann Smith'
    with admin.engine.begin() as c:admin.suppress(c,row['canonical_person_id'],'synthetic objection')
    assert not title_research.projected(reader,rid,[company])
    with reader.engine.connect() as c:assert project_company(reader,c,company,body,ident)[0]['contact_display_name']==''
    for s in (api,worker,reviewer,reader,admin):s.engine.dispose()
