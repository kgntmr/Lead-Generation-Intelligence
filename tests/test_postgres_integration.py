import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
import pytest
from sqlalchemy import select,func,text
from alembic import command
from alembic.config import Config
from lead_engine.store import Store,entities,claims,m
from lead_engine.production_store import source_policies,jobs,schedule,lease,finish,utcnow
from lead_engine.worker import approve_source
from lead_engine.acquisition import RuntimePolicy

@pytest.mark.postgres
def test_postgres_migration_and_concurrent_leases(monkeypatch):
    url=os.environ.get('KW_TEST_POSTGRES_URL')
    if not url:
        if os.environ.get('KW_REQUIRE_POSTGRES')=='1':pytest.fail('Required PostgreSQL service missing')
        pytest.skip('PostgreSQL service unavailable')
    assert url.startswith('postgresql+psycopg://')
    monkeypatch.setenv('KW_DATABASE_URL',url)
    cfg=Config('alembic.ini');command.upgrade(cfg,'head');command.upgrade(cfg,'head')
    store=Store(url,create_schema=False);assert store.engine.dialect.name=='postgresql'
    with store.engine.begin() as c:
        assert c.execute(text('select version()')).scalar_one().startswith('PostgreSQL')
        assert c.execute(text('select version_num from alembic_version')).scalar_one()=='0015_title_wake_approval'
    with ThreadPoolExecutor(max_workers=4) as pool:
        def write(_):
            with store.engine.begin() as c:return store.entity(c,'legal_entity','postgres:fixture','PostgreSQL synthetic')
        ids=list(pool.map(write,range(8)))
    assert len(set(ids))==1
    with store.engine.connect() as c:assert c.execute(select(func.count()).select_from(entities).where(entities.c.id==ids[0])).scalar_one()==1
    manifest={'source_id':'pg-fixture','publisher':'Synthetic','url':'https://example.org/feed','adapter':'rss','version':1,'approved_by':'test','licence':'test','purpose':'test','allowed_fields':['event_title'],'expires_at':(utcnow()+timedelta(days=1)).isoformat(),'interval_seconds':3600}
    approve_source(store,manifest,RuntimePolicy(True))
    with store.engine.begin() as c:assert schedule(c)==1
    def acquire(_):
        with store.engine.begin() as c:return lease(c)
    with ThreadPoolExecutor(max_workers=4) as pool:leases=list(pool.map(acquire,range(4)))
    active=[j for j in leases if j];assert len(active)==1
    with store.engine.begin() as c:finish(c,active[0],'completed')
    store.engine.dispose()
