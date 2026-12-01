import os
from pathlib import Path
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from alembic import command
from alembic.config import Config
from lead_engine.store import Store

@pytest.mark.postgres
def test_runtime_role_isolation(monkeypatch):
    url=os.environ.get('KW_TEST_POSTGRES_URL')
    if not url:
        if os.environ.get('KW_REQUIRE_POSTGRES')=='1':pytest.fail('PostgreSQL required')
        pytest.skip('PostgreSQL unavailable')
    monkeypatch.setenv('KW_DATABASE_URL',url);command.upgrade(Config('alembic.ini'),'head')
    store=Store(url,create_schema=False)
    with store.engine.begin() as c:
        store.source(c,'roles-fixture','Synthetic','https://example.org',True)
        snap=store.snapshot(c,'roles-fixture','b'*64)
        company=store.entity(c,'legal_entity','role:company','Synthetic Role Company')
        person=store.entity(c,'person','role:person','Synthetic Private Person')
        secret=store.claim(c,person,'professional_email_candidate',{'email':'private@example.org'},snap,'test',object_id=company,status='accepted')
        safe=store.claim(c,company,'description','Synthetic industrial company',snap,'test',status='accepted')
        # Execute a fixed, reviewed SQL script, not input-provided SQL.
        c.exec_driver_sql(Path('deploy/roles.sql').read_text())
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_api'))
        assert c.execute(text('SELECT COUNT(*) FROM entities WHERE id=:id'),{'id':person}).scalar_one()==0
        assert c.execute(text('SELECT COUNT(*) FROM claims WHERE id=:id'),{'id':secret}).scalar_one()==0
        assert c.execute(text('SELECT COUNT(*) FROM claims WHERE id=:id'),{'id':safe}).scalar_one()==1
        assert c.execute(text('SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user')).scalar_one() is False
        from lead_engine.deployment import check_runtime
        assert check_runtime(c)
        with pytest.raises(DBAPIError),c.begin_nested():
            c.execute(text('SELECT * FROM verification_requests'))
        with pytest.raises(DBAPIError),c.begin_nested():
            c.execute(text("UPDATE claims SET value_json='tampered' WHERE id=:id"),{'id':safe})
    with store.engine.begin() as c:
        c.execute(text('SET LOCAL ROLE kw_worker'))
        assert c.execute(text('SELECT COUNT(*) FROM entities WHERE id=:id'),{'id':person}).scalar_one()==0
        with pytest.raises(DBAPIError),c.begin_nested():
            c.execute(text("UPDATE claims SET status='accepted' WHERE id=:id"),{'id':safe})
        with pytest.raises(DBAPIError),c.begin_nested():
            store.entity(c,'person','role:new','Forbidden Person')
        # The production worker can use COPY staging without broad grants on suppression.
        from lead_engine.bulk import lock_import, write_batch
        from lead_engine.store import entities, key, legal_name
        lock_import(c)
        ident=key('legal_entity','role:worker-copy')
        write_batch(c,entities,[dict(id=ident,kind='legal_entity',native_id='role:worker-copy',label='Synthetic Worker Company',name_key=legal_name('Synthetic Worker Company'))])
        assert c.execute(text('SELECT COUNT(*) FROM entities WHERE id=:id'),{'id':ident}).scalar_one()==1
    with store.engine.begin() as c:
        from lead_engine.deployment import check_runtime
        with pytest.raises(RuntimeError,match='Unsafe runtime role'):check_runtime(c)
    store.engine.dispose()
