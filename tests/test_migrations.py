from alembic import command
from alembic.config import Config
from sqlalchemy import text,select
from lead_engine.store import Store,entities


def test_legacy_sqlite_adoption(tmp_path,monkeypatch):
    path=tmp_path/'legacy.db';url='sqlite:///'+str(path);monkeypatch.setenv('KW_DATABASE_URL',url)
    cfg=Config('alembic.ini');command.upgrade(cfg,'0001_baseline');s=Store(url,create_schema=False)
    with s.engine.begin() as c:ident=s.entity(c,'legal_entity','legacy:fixture','Synthetic legacy')
    command.upgrade(cfg,'head');command.upgrade(cfg,'head')
    with s.engine.connect() as c:
        assert c.execute(select(entities.c.label).where(entities.c.id==ident)).scalar_one()=='Synthetic legacy'
        assert c.execute(text('select version_num from alembic_version')).scalar_one()=='0017_sales_employee_auth'

def test_sales_activity_upgrade_is_additive(tmp_path,monkeypatch):
    from lead_engine import sales_store as sales
    from sqlalchemy import inspect
    url='sqlite:///'+str(tmp_path/'sales-legacy.db');monkeypatch.setenv('KW_DATABASE_URL',url)
    cfg=Config('alembic.ini');command.upgrade(cfg,'0015_sales_workspace')
    store=Store(url,create_schema=False)
    assert 'sales_outreach_completions' not in inspect(store.engine).get_table_names()
    with store.engine.begin() as c:
        c.execute(sales.imports.insert().values(version=1,digest='migration-fixture',imported_at='2026-01-01',reconciled_at='2026-01-01',counts_json='{}'))
        c.execute(sales.accounts.insert().values(id='legacy',label='Synthetic legacy',profile_json='{}',fingerprint='fixture',source_version=1,
            active=True,approved=False,priority=2,stage='new',version=1,updated_at='2026-01-01'))
        c.execute(sales.activities.insert().values(id='legacy-event',account_id='legacy',actor='legacy-user',kind='contact',
            outcome='connected',note='',at='2026-01-01',payload_hash='legacy-hash'))
    command.upgrade(cfg,'head')
    with store.engine.connect() as c:
        assert c.execute(select(sales.activities.c.note).where(sales.activities.c.id=='legacy-event')).scalar_one()==''
        assert c.execute(select(sales.outreach)).all()==[]
        assert c.execute(text('select version_num from alembic_version')).scalar_one()=='0017_sales_employee_auth'


def test_employee_auth_upgrade_preserves_membership(tmp_path,monkeypatch):
    from lead_engine import sales_store as sales
    from sqlalchemy import inspect
    url='sqlite:///'+str(tmp_path/'sales-auth-legacy.db');monkeypatch.setenv('KW_DATABASE_URL',url)
    cfg=Config('alembic.ini');command.upgrade(cfg,'0016_sales_activity')
    store=Store(url,create_schema=False)
    assert 'sales_employee_credentials' not in inspect(store.engine).get_table_names()
    with store.engine.begin() as c:c.execute(sales.members.insert().values(subject='komova:existing',label='Existing',active=True,version=1,updated_at='2026-01-01'))
    command.upgrade(cfg,'head')
    with store.engine.connect() as c:
        assert c.execute(select(sales.members.c.subject)).scalar_one()=='komova:existing'
        assert c.execute(select(sales.credentials)).all()==[]
        assert c.execute(text('select version_num from alembic_version')).scalar_one()=='0017_sales_employee_auth'
