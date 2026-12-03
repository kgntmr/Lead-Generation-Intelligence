"""Explicit one-off public company-data validation; no private benchmark labels."""
import argparse,json,tempfile,time
from pathlib import Path
from datetime import datetime,timezone,timedelta
from sqlalchemy import select,func
from lead_engine.store import Store,entities,claims,snapshots
from lead_engine.live_cro import BASE,DATASETS,Approval,acquire
from lead_engine.ingestion import import_cro,import_filings

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--confirm-disposable-public-data',action='store_true')
    a=p.parse_args()
    if not a.confirm_disposable_public_data:raise SystemExit('Explicit disposable live validation required')
    s=Store(create_schema=False)
    if s.engine.dialect.name!='postgresql':raise RuntimeError('Actual PostgreSQL required')
    def counts():
        with s.engine.connect() as c:
            return tuple(c.execute(select(func.count()).select_from(t)).scalar_one() for t in (entities,claims,snapshots))
    if counts()!=(0,0,0):raise RuntimeError('Database must be empty')
    start=time.monotonic();reports=[]
    with tempfile.TemporaryDirectory(prefix='kw-live-public-') as root:
        paths=[]
        for dataset,(pkg,resource,name) in DATASETS.items():
            approval=Approval(dataset,f'{BASE}/dataset/{pkg}/resource/{resource}/download/{name}','Explicit live-public-CRO validation',(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())
            report=acquire(s,approval,Path(root),enabled=True)
            reports.append(report)
            paths.append(Path(root)/(report['receipt']['sha256']+('-companies.zip' if dataset=='companies' else '-filings.csv')))
        company,filings=[r['import'] for r in reports]
        assert company['rows']>100000 and company['unique_candidates']>1000
        assert filings['rows']>10000 and filings['unique_filings']>100
        expected=(company['unique_candidates']+filings['unique_filings'],company['candidate_rows']+filings['linked'],2)
        assert counts()==expected
        elapsed=time.monotonic()-start
        replay_start=time.monotonic()
        assert import_cro(s,paths[0])['replayed'] and import_filings(s,paths[1])['replayed']
        assert counts()==expected
        replay=time.monotonic()-replay_start
        # Aggregate receipts only. No raw records, private benchmark or contact data.
        print(json.dumps({'mode':'actual_public_sources_postgresql','reports':reports,'entities':expected[0],'claims':expected[1],'import_seconds':round(elapsed,3),'replay_seconds':round(replay,3)},sort_keys=True))
    s.engine.dispose()

if __name__=='__main__':main()
