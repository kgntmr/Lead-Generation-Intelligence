import os
import pytest
from sqlalchemy import select, text
from alembic import command
from alembic.config import Config
from lead_engine.store import Store, entities
from lead_engine.ingestion import import_cro, import_filings
from lead_engine.indexed_search import refresh_document, rank_hybrid, vector_literal

def test_invalid_vector():
    for value in ([0]*384,[1]*383,[float('nan')]*384):
        with pytest.raises(ValueError):vector_literal(value)

@pytest.mark.postgres
def test_bulk_copy_and_vector_index(monkeypatch,tmp_path):
    url=os.environ.get('KW_TEST_POSTGRES_URL')
    if not url:
        if os.environ.get('KW_REQUIRE_POSTGRES')=='1':pytest.fail('PostgreSQL required')
        pytest.skip('PostgreSQL unavailable')
    monkeypatch.setenv('KW_DATABASE_URL',url)
    command.upgrade(Config('alembic.ini'),'head')
    s=Store(url,create_schema=False)
    p=tmp_path/'companies.csv';p.write_text('company_num,company_name,company_status,nace_v2_code\n98765001,Synthetic Food Ltd,Normal,10.1\n98765001,Duplicate Ltd,Normal,10.1\n98765002,Synthetic Metal Ltd,Normal,24.1\n')
    a=import_cro(s,p);assert a['unique_candidates']==2 and a['candidate_rows']==3
    assert import_cro(s,p)['replayed']
    f=tmp_path/'filings.csv';f.write_text('company_num,submission_num,submissions_accounts_to_date,file_name\n98765001,1,2024-12-31,a.pdf\n')
    assert import_filings(s,f)['linked']==1
    v1=[1.0]+[0.0]*383;v2=[0.0,1.0]+[0.0]*382
    def encode(xs):return [v1 if 'Food' in x else v2 for x in xs]
    with s.engine.begin() as c:
        food=c.execute(select(entities.c.id).where(entities.c.native_id=='CRO:98765001')).scalar_one()
        metal=c.execute(select(entities.c.id).where(entities.c.native_id=='CRO:98765002')).scalar_one()
        assert refresh_document(c,food,'synthetic-v1',encode)
        assert refresh_document(c,metal,'synthetic-v1',encode)
        assert not refresh_document(c,food,'synthetic-v1',encode)
        assert rank_hybrid(c,'food',v1,'synthetic-v1')[0]['id']==food
    with s.engine.begin() as c:
        assert rank_hybrid(c,'food',v1,'synthetic-v1',exact=False)[0]['id']==food
        s.suppress(c,food,'synthetic objection')
        assert c.execute(text('SELECT COUNT(*) FROM company_search_documents WHERE entity_id=:id'),{'id':food}).scalar_one()==0
        assert all(r['id']!=food for r in rank_hybrid(c,'food',v1,'synthetic-v1'))
    s.engine.dispose()
