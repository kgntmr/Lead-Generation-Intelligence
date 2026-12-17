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
        assert c.execute(text('select version_num from alembic_version')).scalar_one()=='0015_title_wake_approval'
