"""Incremental reindexing after evidence changes; single offline embedding worker."""
import argparse, os, time
from sqlalchemy import text
from .store import Store
from .indexed_search import refresh_document,load_encoder

def tick(store,model_id,encode,limit=100):
    if not 1<=limit<=500:raise ValueError('Invalid indexing batch')
    with store.engine.connect() as c:
        ids=list(c.execute(text("""SELECT e.id FROM entities e WHERE e.kind IN ('legal_entity','trading_business','buying_account')
           AND NOT EXISTS(SELECT 1 FROM suppressions s WHERE s.entity_id=e.id)
           AND NOT EXISTS(SELECT 1 FROM company_search_documents d WHERE d.entity_id=e.id AND d.model_id=:model AND (d.expires_at IS NULL OR d.expires_at>now()))
           ORDER BY e.id LIMIT :lim"""),{'model':model_id,'lim':limit}).scalars())
    count=0
    for ident in ids:
        with store.engine.begin() as c:
            count+=refresh_document(c,ident,model_id,encode)
    return count

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--once',action='store_true');args=parser.parse_args()
    digest=os.environ['KW_INDEX_MODEL_SHA256'];model=load_encoder(os.environ['KW_INDEX_MODEL_PATH'],digest)
    store=Store(create_schema=False)
    if store.engine.dialect.name!='postgresql':raise RuntimeError('PostgreSQL required')
    while True:
        count=tick(store,digest,model)
        if args.once:return
        time.sleep(2 if count else 30)
if __name__=='__main__':main()
