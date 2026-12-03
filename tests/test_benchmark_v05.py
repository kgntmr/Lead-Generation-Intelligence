import csv,json,hashlib
import pytest
from lead_engine.contact_benchmark import ORIGINAL,prepare,freeze,evaluate,write_private,sha
from lead_engine.taxonomy import build,search

def test_benchmark_isolated_labels_and_joint_match(tmp_path):
    ref=tmp_path/'reference.csv';i=tmp_path/'inputs.json';l=tmp_path/'labels.json';p=tmp_path/'pred.json';f=tmp_path/'freeze.json'
    row={k:'' for k in ORIGINAL};row.update(company_name='Synthetic Company',company_domain='example.org',contact_first_name='Synthetic',contact_last_name='Contact',contact_job_title='CFO',contact_linkedin_profile_url='https://www.linkedin.com/in/synthetic-contact',contact_email_address='synthetic@example.org',contact_email_address_status='deliverable')
    with ref.open('w',newline='') as file:
        w=csv.DictWriter(file,fieldnames=ORIGINAL);w.writeheader();w.writerow(row)
    report=prepare(ref,i,l);assert report['rows']==1
    inp=json.loads(i.read_text());assert set(inp['items'][0])=={'id','company_name','company_domain'}
    assert 'synthetic@example.org' not in i.read_text()
    with pytest.raises(ValueError):prepare(ref,tmp_path/'fresh.json',tmp_path/'fresh-label.json',i)
    ident=inp['items'][0]['id'];wrong={**row,'contact_last_name':'Different'}
    write_private(p,{'input_sha256':sha(i),'reference_sha256':sha(ref),'commit':'synthetic','mode':'contract','predictions':[{'id':ident,'rows':[wrong,row]}]})
    freeze(p,f);r=evaluate(p,f,l)
    assert r['joint_identity_role_profile_top1']==0 and r['joint_identity_role_profile_top3']==1
    assert r['joint_email_top1']==0 and r['benchmark_pass'] is False
    p.write_text('{}')
    with pytest.raises(ValueError):evaluate(p,f,l)

def test_versioned_taxonomy(tmp_path):
    esco=tmp_path/'esco.csv';onet=tmp_path/'onet.tsv'
    esco.write_text('conceptUri,preferredLabel,altLabels\nexample:1,Finance Director,Director of Finance\n')
    onet.write_text('O*NET-SOC Code\tJob Title\n11-3031.00\tFinancial Manager\n')
    idx=build(esco,hashlib.sha256(esco.read_bytes()).hexdigest(),onet,hashlib.sha256(onet.read_bytes()).hexdigest(),'synthetic')
    assert len(idx['items'])==3 and search(idx,'director')[0]['source']=='ESCO'
    with pytest.raises(ValueError):build(esco,'0'*64,onet,hashlib.sha256(onet.read_bytes()).hexdigest(),'synthetic')
