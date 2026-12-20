import hashlib
import io
import json
import sqlite3
import zipfile
from datetime import date,timedelta
from pathlib import Path
import pytest

from lead_engine.sales_drive_bundle import compact,validate_bundle,sha
from lead_engine.sales_drive_sync import latest,download
from lead_engine.sales_import import portable

A='research_company:'+'1'*32
P='research_person:'+'2'*32
Q='research_person:'+'3'*32

def sample():
    c=sqlite3.connect(':memory:')
    c.executescript('''PRAGMA application_id=1263290673;
    CREATE TABLE entities(id TEXT PRIMARY KEY,kind TEXT,label TEXT);
    CREATE TABLE claims(id TEXT PRIMARY KEY,subject_id TEXT,object_id TEXT,predicate TEXT,value_json TEXT,locator TEXT,status TEXT);
    CREATE TABLE suppressions(entity_id TEXT PRIMARY KEY);
    CREATE TABLE market_segments(company TEXT,revision INTEGER,data TEXT);''')
    c.executemany('INSERT INTO entities VALUES(?,?,?)',[(A,'research_company','Synthetic Ltd'),(P,'research_person','Synthetic Person'),(Q,'research_person','Other Synthetic')])
    c.execute('INSERT INTO suppressions VALUES(?)',(Q,))
    c.execute('INSERT INTO market_segments VALUES(?,?,?)',(A,1,json.dumps({'industries':['Manufacturing'],'private_note':'OMIT THIS'})))
    def claim(i,sub,pred,val,basis='observed',obj=A):
        payload={'reported':val,'checked':date.today().isoformat(),'as_of':'Synthetic','basis':basis,'review_due':(date.today()+timedelta(days=20)).isoformat()}
        c.execute('INSERT INTO claims VALUES(?,?,?,?,?,?,?)',(i,sub,obj,pred,json.dumps(payload),'https://example.org/team','pending'))
    claim('r',P,'candidate_role','Finance Director');claim('r2',Q,'candidate_role','CEO')
    claim('good',P,'reported_work_email','synthetic@example.org')
    claim('pred',P,'predicted_work_email','guessed@example.org','predicted')
    claim('old',P,'reported_work_email','old@example.org','historical')
    claim('blocked',Q,'reported_work_email','blocked@example.org')
    claim('rel',P,'professional_relationship','OMIT THIS',obj=Q)
    claim('generic',A,'general_inbox','info@example.org',obj=None)
    c.commit();data=c.serialize();c.close()
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        z.writestr('market.sqlite',data);z.writestr('SHA256',sha(data));z.writestr('runs.json','PRIVATE JOURNAL')
    return out.getvalue()

def test_projection_equivalence_and_minimisation(tmp_path):
    source=sample();name,bundle=compact(source,34)
    assert compact(source,34)==(name,bundle)
    assert validate_bundle(name,bundle)==(34,sha(source))
    p=tmp_path/'original.zip';p.write_bytes(source)
    q=tmp_path/name;q.write_bytes(bundle)
    assert portable(p)[1:]==portable(q)[1:]
    with zipfile.ZipFile(q) as z:
        c=sqlite3.connect(':memory:');c.deserialize(z.read('market.sqlite'))
        assert {x[0] for x in c.execute('SELECT id FROM claims')}=={'r','r2','good','blocked','generic'}
        assert 'private_note' not in c.execute('SELECT data FROM market_segments').fetchone()[0]
        assert 'PRIVATE JOURNAL' not in z.read('runs.json').decode()
        c.close()

def test_tamper_and_version():
    name,bundle=compact(sample(),34)
    with pytest.raises(ValueError):validate_bundle(name,bundle+b'x')
    with pytest.raises(ValueError):validate_bundle(name.replace('v34-','v35-'),bundle)
    with pytest.raises(ValueError):compact(sample(),True)

def test_latest_conflict_and_replay():
    name,bundle=compact(sample(),34)
    row={'name':name,'id':'id-a','sha256Checksum':sha(bundle),'size':str(len(bundle))}
    assert latest([{'name':'probe'},row,{**row,'id':'id-b'}])==row
    with pytest.raises(ValueError):latest([row,{**row,'id':'id-b','sha256Checksum':'bad'}])
    conflict=name.replace(sha(bundle),'a'*64)
    with pytest.raises(ValueError):latest([row,{**row,'name':conflict,'id':'id-b'}])
    assert latest([{'name':'probe'}]) is None

def test_bounded_download():
    import httpx
    data=b'probe'
    row={'id':'synthetic-file-id','size':str(len(data)),'sha256Checksum':sha(data)}
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=data))) as client:
        assert download(client,row,{},5)==data
        with pytest.raises(ValueError):download(client,row,{},4)
        with pytest.raises(ValueError):download(client,{**row,'sha256Checksum':'bad'},{},5)

@pytest.mark.postgres
def test_restricted_import_role_and_live_suppression(monkeypatch,tmp_path):
    import os
    from urllib.parse import urlsplit,urlunsplit
    from sqlalchemy import text
    from alembic import command
    from alembic.config import Config
    from lead_engine.store import Store
    from lead_engine.sales_import import apply,ID
    from lead_engine.store import suppressions
    from sqlalchemy import select
    url=os.environ.get('KW_TEST_POSTGRES_URL')
    if not url:
        if os.environ.get('KW_REQUIRE_POSTGRES')=='1':pytest.fail('PostgreSQL required')
        pytest.skip('PostgreSQL unavailable')
    monkeypatch.setenv('KW_DATABASE_URL',url)
    command.upgrade(Config('alembic.ini'),'head')
    admin=Store(url,create_schema=False)
    password='synthetic-import-test-password-not-for-production'
    monkeypatch.setenv('KW_MIGRATION_DATABASE_URL',url)
    monkeypatch.setenv('KLI_DRIVE_IMPORT_DB_PASSWORD',password)
    from lead_engine.sales_drive_provision import provision
    provision()
    parts=urlsplit(url)
    host=parts.netloc.rsplit('@',1)[-1]
    role_url=urlunsplit((parts.scheme,'kw_sales_import_login:'+password+'@'+host,parts.path,parts.query,parts.fragment))
    worker=Store(role_url,create_schema=False)
    try:
        legacy=[]
        # A known live graph-ID suppression is reconciled in the same transaction.
        with admin.engine.begin() as c:
            c.execute(text("INSERT INTO entities(id,kind,label,name_key) VALUES (:id,'research_person','Synthetic','synthetic') ON CONFLICT DO NOTHING"),{'id':P})
            c.execute(text("INSERT INTO suppressions(entity_id,reason,at) VALUES (:id,'synthetic test','2026-01-01') ON CONFLICT DO NOTHING"),{'id':P})
        p=tmp_path/'source.zip';p.write_bytes(full_sample())
        digest,a,contacts,blocked=portable(p)
        with admin.engine.connect() as c:
            version=c.execute(text('SELECT coalesce(max(version),0)+1 FROM sales_imports')).scalar_one()
            legacy=[dict(row) for row in c.execute(select(suppressions)).mappings() if not ID.fullmatch(row['entity_id'])]
        from lead_engine.market_research_import import parse
        graph=parse(f'kli-market-v{version}-{digest}.zip',p.read_bytes())
        # Earlier integration tests leave non-graph synthetic IDs. Prove refusal,
        # then isolate the fixture and restore those rows in teardown.
        if legacy:
            with pytest.raises(ValueError,match='Unmapped live suppression'):apply(worker,version,digest,a,contacts,blocked,reconcile_live=True,graph_snapshot=graph)
            with admin.engine.begin() as c:c.execute(suppressions.delete().where(suppressions.c.entity_id.in_([r['entity_id'] for r in legacy])))
        assert apply(worker,version,digest,a,contacts,blocked,reconcile_live=True,graph_snapshot=graph)['contact_channels']==0
        with worker.engine.connect() as c:
            assert c.execute(text('SELECT 1 FROM sales_blocks WHERE id=:id'),{'id':P}).scalar_one()==1
            assert not c.execute(text("SELECT has_table_privilege(current_user,'public.sales_members','INSERT')")).scalar_one()
            assert c.execute(text('SELECT count(*) FROM market_research_nodes WHERE version=:v'),{'v':version}).scalar_one()==3
            assert not c.execute(text("SELECT has_table_privilege(current_user,'public.market_research_archives','SELECT')")).scalar_one()
            assert not c.execute(text("SELECT has_table_privilege(current_user,'public.suppressions','UPDATE')")).scalar_one()
            assert not c.execute(text("SELECT has_column_privilege(current_user,'public.sales_accounts','assignee','UPDATE')")).scalar_one()
        assert apply(worker,version,digest,a,contacts,blocked,reconcile_live=True)['state']=='already_imported'
    finally:
        worker.engine.dispose()
        # This test runs only on the dedicated integration database.
        with admin.engine.begin() as c:
            c.execute(text("DELETE FROM suppressions WHERE entity_id=:id"),{'id':P})
            from sqlalchemy.dialects.postgresql import insert
            for row in legacy:c.execute(insert(suppressions).values(**row).on_conflict_do_nothing())
            c.execute(text("DELETE FROM sales_blocks WHERE id IN (:p,:q)"),{'p':P,'q':Q})
            c.execute(text("DELETE FROM sales_contacts WHERE account_id=:a"),{'a':A})
            c.execute(text("DELETE FROM sales_accounts WHERE id=:a"),{'a':A})
            c.execute(text("DELETE FROM sales_imports WHERE digest=:d"),{'d':sha(full_sample())})
            for t in ('market_research_claims','market_research_nodes','market_research_archives','market_research_versions'):
                c.execute(text(f'DELETE FROM {t} WHERE version=:v'),{'v':version})
            c.execute(text('DROP FUNCTION public.kw_sales_import_live_blocks()'))
            from lead_engine.market_research_store import TABLES as graph_tables
            for table in graph_tables:c.execute(text(f'DROP POLICY IF EXISTS kw_market_import ON public.{table.name}'))
            for table in ('sales_imports','sales_accounts','sales_contacts','sales_blocks'):
                c.execute(text(f'DROP POLICY kw_import_scope ON public.{table}'))
            c.execute(text('DROP OWNED BY kw_sales_import_login,kw_sales_import'))
            c.execute(text('DROP ROLE kw_sales_import_login,kw_sales_import'))
        admin.engine.dispose()

def test_existing_apply_and_update_unchanged(tmp_path):
    from lead_engine.store import Store
    from lead_engine.sales_import import apply
    p=tmp_path/'source.zip';p.write_bytes(sample())
    digest,a,c,b=portable(p)
    store=Store('sqlite:///:memory:')
    assert apply(store,1,digest,a,c,b)['contact_channels']==1
    assert apply(store,1,digest,a,c,b)['state']=='already_imported'
    assert apply(store,2,'a'*64,a,c,b)['contact_channels']==1
    with pytest.raises(ValueError):apply(store,3,'b'*64,a,c,b,reconcile_live=True)

def test_safe_connection_diagnostic(monkeypatch,capsys):
    from lead_engine.sales_drive_sync import main
    monkeypatch.setenv('KLI_DRIVE_SERVICE_ACCOUNT_JSON','not-json-TEST-SECRET-DO-NOT-LOG')
    monkeypatch.setenv('KLI_DRIVE_FOLDER_ID','synthetic-folder-id')
    with pytest.raises(SystemExit):main()
    msg=capsys.readouterr().err
    assert json.loads(msg)=={'state':'blocked','stage':'configuration','error_kind':'JSONDecodeError','http_status':None}
    assert 'TEST-SECRET' not in msg


def full_sample():
    out=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(sample())) as old:
        c=sqlite3.connect(':memory:');c.deserialize(old.read('market.sqlite'))
        c.executescript('CREATE TABLE sources(id TEXT PRIMARY KEY); CREATE TABLE snapshots(id TEXT PRIMARY KEY); CREATE TABLE market_profiles(id TEXT PRIMARY KEY); CREATE TABLE market_events(id TEXT PRIMARY KEY);')
        c.execute('UPDATE claims SET predicate=? WHERE id=?',('co_director_with','rel'))
        c.execute("UPDATE claims SET status='inferred' WHERE id='pred'")
        c.commit();data=c.serialize();c.close()
    with zipfile.ZipFile(out,'w') as z:
        z.writestr('market.sqlite',data);z.writestr('SHA256',sha(data));z.writestr('runs.json','[]')
    return out.getvalue()


def test_full_graph_atomic_backfill(tmp_path,monkeypatch):
    from lead_engine.market_research_import import parse,write
    from lead_engine import market_research_store as research
    from lead_engine.store import Store
    from lead_engine.sales_import import apply
    from sqlalchemy import select
    full=full_sample();digest=sha(full);name='kli-market-v34-'+digest+'.zip'
    snap=parse(name,full)
    assert snap['counts']=={'people':2,'companies':1,'claims':8,'relationship_claims':3}
    assert next(r for r in snap['claims'] if r['id']=='rel')['directed'] is False
    assert next(r for r in snap['claims'] if r['id']=='pred')['relation_kind'] is None
    with pytest.raises(ValueError):parse(name,full+b'x')
    n,b=compact(full,34);p=tmp_path/n;p.write_bytes(b);_,a,contacts,blocked=portable(p)
    store=Store('sqlite:///:memory:')
    assert apply(store,34,digest,a,contacts,blocked)['contact_channels']==1
    assert apply(store,34,digest,a,contacts,blocked,graph_snapshot=snap)['graph_state']=='imported'
    assert apply(store,34,digest,a,contacts,blocked,graph_snapshot=snap)['graph_state']=='already_imported'
    with store.engine.connect() as c:
        assert c.execute(select(research.archives.c.archive)).scalar_one()==full
        assert len(c.execute(select(research.claims)).all())==8
    with pytest.raises(ValueError):apply(store,34,'a'*64,a,contacts,blocked,graph_snapshot=snap)
    empty=Store('sqlite:///:memory:')
    import lead_engine.market_research_import as importer
    def fail(c,*args):
        write(c,*args)
        raise ValueError('synthetic rollback')
    monkeypatch.setattr(importer,'write',fail)
    with pytest.raises(ValueError):apply(empty,34,digest,a,contacts,blocked,graph_snapshot=snap)
    from lead_engine.sales_store import imports
    with empty.engine.connect() as c:
        assert c.execute(select(imports)).first() is None
        assert c.execute(select(research.archives)).first() is None
