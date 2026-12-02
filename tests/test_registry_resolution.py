import csv,json,hashlib
from lead_engine.registry_resolution import resolve
from lead_engine.demand import LeadRequest,submit,step,status

def test_missing_nace_can_be_explicit_provisional_but_not_qualified(prod_store,tmp_path):
    company=tmp_path/'companies.csv'
    with company.open('w',newline='') as f:
        writer=csv.writer(f);writer.writerow(['company_num','company_name','company_status','nace_v2_code'])
        writer.writerows([['9001','Synthetic Unknown Ltd','Normal',''],['9002','Synthetic Outside Ltd','Normal','64.20'],['9003','Synthetic Duplicate Ltd','Normal',''],['9004','Synthetic Duplicate Ltd','Normal','']])
    manifest=tmp_path/'inputs.json'
    ids=['a'*24,'b'*24,'c'*24]
    manifest.write_text(json.dumps({'reference_sha256':'f'*64,'items':[{'id':i,'company_name':name,'company_domain':'example.org'} for i,name in zip(ids,['Synthetic Unknown','Synthetic Outside','Synthetic Duplicate'])]}))
    result=resolve(prod_store,manifest,company,expected_sha256=hashlib.sha256(company.read_bytes()).hexdigest())
    assert result['resolution_counts']=={'activity_unknown':1,'outside_or_unmapped_modern_sector':1,'ambiguous_registry_identity':1}
    assert set(result['account_ids'])=={ids[0]}
    account=result['account_ids'][ids[0]]
    body=LeadRequest(count=1,request_key='explicit-unknown',account_ids=[account],only_new=False)
    ident=submit(prod_store,'synthetic',body);step(prod_store,'synthetic',ident)
    s=status(prod_store,'synthetic',ident)
    assert not s['qualified'] and len(s['provisional'])==1
    body=LeadRequest(count=1,request_key='unscoped-unknown',only_new=False)
    ident=submit(prod_store,'synthetic',body);step(prod_store,'synthetic',ident)
    s=status(prod_store,'synthetic',ident)
    assert not s['qualified'] and not s['provisional']
