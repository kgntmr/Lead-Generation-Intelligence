"""Private full-volume regression. Never invoke on production or public CI."""
import argparse, json, time, resource
from pathlib import Path
from sqlalchemy import select, func
from lead_engine.store import Store, entities, claims, snapshots
from lead_engine.ingestion import import_cro, import_filings, sha_file

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--companies',type=Path,required=True)
    p.add_argument('--filings',type=Path,required=True)
    p.add_argument('--reference',type=Path,default=Path('config/CRO-REFERENCE.json'))
    p.add_argument('--confirm-disposable',action='store_true')
    p.add_argument('--allow-sqlite',action='store_true')
    args=p.parse_args()
    if not args.confirm_disposable:raise SystemExit('Explicit disposable database confirmation required')
    ref=json.loads(args.reference.read_text())
    for path,name in ((args.companies,'companies.csv.zip'),(args.filings,'financial_statements_2024.csv')):
        if sha_file(path)!=ref['files'][name]['sha256'] or path.stat().st_size!=ref['files'][name]['bytes']:
            raise SystemExit('Reference snapshot mismatch')
    s=Store(create_schema=False)
    if s.engine.dialect.name!='postgresql' and not args.allow_sqlite:raise SystemExit('PostgreSQL required')
    with s.engine.connect() as c:
        if any(c.execute(select(func.count()).select_from(t)).scalar_one() for t in (entities,claims,snapshots)):
            raise SystemExit('Regression database must be empty')
    start=time.monotonic();a=import_cro(s,args.companies);b=import_filings(s,args.filings);elapsed=time.monotonic()-start
    expected=ref['company_counts'];f=ref['filing_counts']
    assert (a['rows'],a['normal'],a['candidate_rows'],a['missing_modern_code'],a['unique_candidates'])==(expected['rows'],expected['normal'],expected['sector_candidate_rows'],expected['missing_modern_code'],ref['unique_candidate_company_ids'])
    assert (b['rows'],b['linked'],b['not_in_candidate_store'],b['unique_filings'])==(f['rows'],f['linked_rows'],f['not_in_candidate_store'],ref['unique_linked_filings'])
    with s.engine.connect() as c:
        n=c.execute(select(func.count()).select_from(entities)).scalar_one();k=c.execute(select(func.count()).select_from(claims)).scalar_one()
    assert n==ref['unique_candidate_company_ids']+ref['unique_linked_filings']
    assert k==expected['sector_candidate_rows']+f['linked_rows']
    start=time.monotonic();assert import_cro(s,args.companies)['replayed'];assert import_filings(s,args.filings)['replayed'];replay=time.monotonic()-start
    print(json.dumps({'backend':s.engine.dialect.name,'company':a,'filings':b,'entities':n,'claims':k,'import_seconds':elapsed,'replay_seconds':replay,'peak_rss_kib_linux':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},indent=2))
    assert elapsed<=600 and replay<=60

if __name__=='__main__':main()
