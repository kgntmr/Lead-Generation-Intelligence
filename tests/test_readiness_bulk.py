import csv, json, zipfile
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func
import pytest
from lead_engine.store import Store, entities, claims, key
from lead_engine.ingestion import import_cro, import_filings
from lead_engine.live_cro import Approval, DATASETS, check_catalogue, validate_file, acquire

def test_bulk_duplicate_and_replay(tmp_path):
    s=Store('sqlite:///'+str(tmp_path/'bulk.db'))
    p=tmp_path/'companies.csv'
    p.write_text('company_num,company_name,company_status,nace_v2_code\n1,First Ltd,Normal,10.51\n1,Alternate Ltd,Normal,46.1\n2,Second Ltd,Normal,46.1\n')
    a=import_cro(s,p)
    assert a['candidate_rows']==3 and a['unique_candidates']==2
    with s.engine.begin() as c:
        assert c.execute(select(entities.c.label).where(entities.c.id==key('legal_entity','CRO:1'))).scalar_one()=='First Ltd'
        assert c.execute(select(func.count()).select_from(claims)).scalar_one()==3
        s.suppress(c,key('legal_entity','CRO:1'),'test')
    assert import_cro(s,p)['replayed']
    f=tmp_path/'filings.csv'
    f.write_text('company_num,submission_num,submissions_accounts_to_date,file_name\n1,7,2024-12-31,a.pdf\n2,8,2024-12-31,b.pdf\n2,8,2024-12-31,b.pdf\n')
    out=import_filings(s,f)
    assert out['linked']==2 and out['unique_filings']==1
    assert import_filings(s,f)['replayed']

def approval():
    pkg,rid,filename=DATASETS['companies']
    return Approval('companies',f'https://opendata.cro.ie/dataset/{pkg}/resource/{rid}/download/{filename}','synthetic',(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())

def test_cro_manifest_and_zip_guard(tmp_path):
    a=approval();pkg,rid,_=DATASETS['companies']
    good={'success':True,'result':{'id':pkg,'license_id':'CC-BY-4.0','resources':[{'id':rid,'state':'active','url':a.resource_url}]}}
    assert check_catalogue(json.dumps(good).encode(),a)['id']==rid
    good['result']['resources'][0]['url']='https://evil.example/companies.zip'
    with pytest.raises(PermissionError):check_catalogue(json.dumps(good).encode(),a)
    with pytest.raises(PermissionError):acquire(None,a,tmp_path,enabled=False)
    p=tmp_path/'bad.zip'
    with zipfile.ZipFile(p,'w') as z:z.writestr('../companies.csv','synthetic')
    with pytest.raises(ValueError):validate_file(p,'companies')

@pytest.mark.perf
def test_bulk_100000(tmp_path):
    import time
    p=tmp_path/'large.csv'
    with p.open('w') as f:
        f.write('company_num,company_name,company_status,nace_v2_code\n')
        for i in range(100000):f.write(f'{i+1},Synthetic {i},Normal,46.1\n')
    s=Store('sqlite:///'+str(tmp_path/'large.db'))
    t=time.monotonic();a=import_cro(s,p);elapsed=time.monotonic()-t
    t=time.monotonic();b=import_cro(s,p);replay=time.monotonic()-t
    print(f'BULK companies=100000 elapsed={elapsed:.3f}s replay={replay:.3f}s')
    assert a['unique_candidates']==100000 and b['replayed'] and elapsed<120 and replay<5
