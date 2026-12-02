"""Private benchmark preparation, actual API runner, freeze and historical evaluation.

The label file is not read by the runner. Exact historical agreement is not
present-day identity truth. Review and provider receipts remain separate gates.
"""
import csv,json,hashlib,math,os,re,time,unicodedata
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
from .contact_export import FIELDS
from .titles import linkedin_reference

ORIGINAL=FIELDS[:20]
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def write_private(path,obj):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(obj,f,ensure_ascii=False,sort_keys=True,indent=2)
def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def norm(s):return ' '.join(unicodedata.normalize('NFKC',str(s or '')).casefold().split())
def domain(s):
    s=norm(s);return s.removeprefix('www.').rstrip('.')
def prepare(reference,input_path,label_path,exclude=None):
    if Path(input_path).resolve()==Path(label_path).resolve():raise ValueError('Separate input and label files required')
    with open(reference,encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        if reader.fieldnames!=ORIGINAL:raise ValueError('Original CSV header contract mismatch')
        rows=list(reader)
    domains=[domain(r['company_domain']) for r in rows]
    if not rows or len(set(domains))!=len(rows) or not all(domains):raise ValueError('Unique company domains required')
    if exclude and set(domains)&{r['company_domain'] for r in read_json(exclude)['items']}:raise ValueError('Fresh cohort overlaps prior companies')
    digest=sha(reference);inputs=[];labels=[]
    for i,r in enumerate(rows):
        ident=hashlib.sha256((digest+':'+str(i)).encode()).hexdigest()[:24]
        inputs.append({'id':ident,'company_name':r['company_name'],'company_domain':domains[i]})
        labels.append({'id':ident,'reference':r})
    write_private(input_path,{'reference_sha256':digest,'items':inputs})
    write_private(label_path,{'reference_sha256':digest,'items':labels})
    return {'rows':len(rows),'reference_sha256':digest,'nonblank':{k:sum(bool(norm(r[k])) for r in rows) for k in ORIGINAL}}

def run(input_path,resolution_path,output_path,commit,base_url='https://leads.komodoworks.com'):
    """Actual authenticated API only. Resolution is company-only, independently reviewed."""
    import httpx
    from .titles import CONCEPTS
    if base_url!='https://leads.komodoworks.com':raise ValueError('Fixed private dashboard origin required')
    inputs=read_json(input_path);resolution=read_json(resolution_path)
    if resolution['input_sha256']!=sha(input_path):raise ValueError('Resolution input mismatch')
    mapping=resolution['account_ids'];predictions=[]
    cookie=os.environ['KW_BENCHMARK_COOKIE'];csrf=os.environ['KW_BENCHMARK_CSRF']
    # Only the existing authenticated owner session; never submit benchmark answers.
    headers={'Cookie':cookie,'X-CSRF-Token':csrf,'Origin':base_url,'Accept':'application/json'}
    with httpx.Client(base_url=base_url,headers=headers,timeout=25,follow_redirects=False,trust_env=False) as client:
        for i in inputs['items']:
            account=mapping.get(i['id'])
            if not isinstance(account,str) or not re.fullmatch(r'legal_entity:[a-f0-9]{32}',account):
                predictions.append({'id':i['id'],'rows':[],'state':'unresolved_company'});continue
            body={'request_key':'benchmark_'+i['id']+'_'+commit[:12],'count':1,'contacts_per_company':3,'title_ids':list(CONCEPTS),'only_new':False,'include_provisional':True,'account_ids':[account]}
            response=client.post('/v1/lead-requests',json=body);response.raise_for_status();rid=response.json()['id']
            status=client.post('/v1/lead-requests/'+rid+'/advance');status.raise_for_status()
            if status.json()['state']!='completed':raise RuntimeError('Bounded company selection incomplete')
            research=status.json().get('research',{})
            if research.get('state')=='not_requested':
                r=client.post('/v1/lead-requests/'+rid+'/research')
                if r.status_code==202:research=r.json()
                else:research={'state':'blocked_worker_unavailable'}
            for _ in range(60):
                if research.get('state') not in {'pending','running'}:break
                time.sleep(2);r=client.get('/v1/lead-requests/'+rid+'/research');r.raise_for_status();research=r.json()
            r=client.get('/v1/lead-requests/'+rid+'/contacts')
            rows=r.json()['items'] if r.status_code==200 else []
            predictions.append({'id':i['id'],'request_id':rid,'state':research.get('state','unknown'),'live_discovery':research.get('live_discovery',False),'rows':rows[:3]})
    write_private(output_path,{'input_sha256':sha(input_path),'reference_sha256':inputs['reference_sha256'],'commit':commit,'mode':'actual_api','predictions':predictions})
    return {'rows':len(predictions),'live_research_requests':sum(x.get('live_discovery') is True for x in predictions)}

def freeze(predictions_path,receipt_path):
    p=read_json(predictions_path)
    write_private(receipt_path,{'predictions_sha256':sha(predictions_path),'input_sha256':p['input_sha256'],'reference_sha256':p['reference_sha256'],'commit':p['commit'],'frozen_at':datetime.now(timezone.utc).isoformat()})

def compare(field,a,b):
    if not norm(b) or not norm(a):return False
    if field=='contact_linkedin_profile_url':return linkedin_reference(a)==linkedin_reference(b) and linkedin_reference(a) is not None
    if field=='company_domain':return domain(a)==domain(b)
    return norm(a)==norm(b)
def wilson(k,n):
    if not n:return None
    z=1.959963984540054;p=k/n;den=1+z*z/n
    center=(p+z*z/(2*n))/den;radius=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return [round(max(0,center-radius),4),round(min(1,center+radius),4)]
def evaluate(predictions_path,receipt_path,label_path):
    freeze_data=read_json(receipt_path)
    if sha(predictions_path)!=freeze_data['predictions_sha256']:raise ValueError('Predictions changed after freeze')
    pred=read_json(predictions_path);labels=read_json(label_path)
    if pred['reference_sha256']!=labels['reference_sha256'] or pred['input_sha256']!=freeze_data['input_sha256']:raise ValueError('Benchmark identity mismatch')
    items=pred['predictions'];mapping={r['id']:r for r in items}
    if len(mapping)!=len(items):raise ValueError('Duplicate prediction row')
    field_stats={k:{'denominator':0,'top1_exact':0,'top3_exact':0,'returned_top1':0} for k in ORIGINAL if k not in {'company_name','company_domain'}}
    joint=joint3=email_joint=positive=0;direct=fall=0
    identity=['contact_first_name','contact_last_name','contact_job_title','contact_linkedin_profile_url']
    def joint_match(row,ref,fields):
        return compare('company_domain',row.get('company_domain'),ref['company_domain']) and all(compare(k,row.get(k),ref[k]) for k in fields)
    for label in labels['items']:
        ref=label['reference'];rs=mapping.get(label['id'],{}).get('rows',[])[:3];top=rs[0] if rs else {}
        for k,st in field_stats.items():
            if not norm(ref[k]):continue
            st['denominator']+=1;st['returned_top1']+=bool(norm(top.get(k)))
            st['top1_exact']+=joint_match(top,ref,['contact_first_name','contact_last_name',k]) if k.startswith('contact_') else joint_match(top,ref,[k])
            st['top3_exact']+=any(joint_match(r,ref,['contact_first_name','contact_last_name',k]) if k.startswith('contact_') else joint_match(r,ref,[k]) for r in rs)
        j=joint_match(top,ref,identity);joint+=j;joint3+=any(joint_match(r,ref,identity) for r in rs)
        if norm(ref['contact_email_address']):
            email_match=joint_match(top,ref,identity+['contact_email_address']);email_joint+=email_match
            if ref['contact_email_address_status']=='deliverable' and email_match and top.get('contact_email_address_status')=='deliverable' and top.get('contact_email_catch_all')=='no' and top.get('contact_mailbox_provider') and top.get('contact_mailbox_checked_at'):positive+=1
        direct+=bool(top.get('contact_phone_number') and top.get('contact_phone_status')=='published_association_reviewed')
        fall+=any(bool(top.get(k)) for k in ('company_phone_number','department_phone_number','company_email_address','department_email_address','company_contact_page_url'))
    for st in field_stats.values():
        n=st['denominator'];st['target_60pct']=math.ceil(.6*n) if n else None;st['top1_exact_ci95']=wilson(st['top1_exact'],n)
    return {'mode':pred['mode'],'rows':len(labels['items']),'fields':field_stats,'joint_identity_role_profile_top1':joint,'joint_identity_role_profile_top3':joint3,'joint_email_top1':email_joint,'provider_reported_positive_exact':positive,'direct_phone_rows':direct,'fallback_rows':fall,'independent_current_truth_gate':'requires_private_adjudication_and_provider_receipts','benchmark_pass':False,'reason':'Historical agreement alone cannot establish independently reviewed current truth'}

def main():
    import argparse
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='command',required=True)
    a=sub.add_parser('prepare');a.add_argument('reference');a.add_argument('inputs');a.add_argument('labels');a.add_argument('--exclude')
    a=sub.add_parser('run');a.add_argument('inputs');a.add_argument('resolution');a.add_argument('predictions');a.add_argument('--commit',required=True)
    a=sub.add_parser('freeze');a.add_argument('predictions');a.add_argument('receipt')
    a=sub.add_parser('evaluate');a.add_argument('predictions');a.add_argument('receipt');a.add_argument('labels')
    a=p.parse_args()
    if a.command=='prepare':result=prepare(a.reference,a.inputs,a.labels,a.exclude)
    elif a.command=='run':result=run(a.inputs,a.resolution,a.predictions,a.commit)
    elif a.command=='freeze':freeze(a.predictions,a.receipt);result={'frozen':True}
    else:result=evaluate(a.predictions,a.receipt,a.labels)
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
