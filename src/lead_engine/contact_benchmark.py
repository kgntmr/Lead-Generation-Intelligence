"""Private benchmark preparation, actual API runner, freeze and historical evaluation.

The label file is not read by the runner. Exact historical agreement is not
present-day identity truth. Review and provider receipts remain separate gates.
"""
import csv,json,hashlib,math,os,re,time,unicodedata,tempfile
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
from .contact_export import FIELDS
from .titles import linkedin_reference

ORIGINAL=FIELDS[:20]
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def write_private(path,obj):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    # Atomic publication of a complete private receipt. No partial JSON
    # after interruption and no replacement of prior immutable evidence.
    fd,tmp=tempfile.mkstemp(prefix='.receipt-',dir=p.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(obj,f,ensure_ascii=False,sort_keys=True,indent=2)
            f.flush();os.fsync(f.fileno())
        os.link(tmp,p)
        if os.name=='posix':
            directory=os.open(p.parent,os.O_RDONLY)
            try:os.fsync(directory)
            finally:os.close(directory)
    finally:os.unlink(tmp)
def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def norm(s):return ' '.join(unicodedata.normalize('NFKC',str(s or '')).casefold().split())
def domain(s):
    s=norm(s);return s.removeprefix('www.').rstrip('.')
def prepare(reference,input_path,label_path,exclude=None,*,original=False):
    if original and sha(reference)!='d14edc3abc2cbeb80b311fc0f998a7b06cb525cc5cae8ee00752d84314e4cb18':raise ValueError('Original reference hash mismatch')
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

def run(input_path,resolution_path,output_path,commit,base_url='https://leads.komodoworks.com',*,local=False):
    """Actual authenticated API with private, durable per-account checkpoints.

    Same idempotency key on retry. Transport/server failures never remove a
    cohort member. No reference labels or provider secrets enter checkpoints.
    """
    import httpx
    from .titles import CONCEPTS
    if base_url!='https://leads.komodoworks.com':
        p=urlsplit(base_url)
        if not local or p.scheme!='http' or p.hostname not in {'localhost','127.0.0.1','::1'} or p.username or p.password or p.query or p.fragment or p.path:raise ValueError('Fixed private dashboard or explicit isolated loopback origin required')
    inputs=read_json(input_path);resolution=read_json(resolution_path)
    if resolution['input_sha256']!=sha(input_path):raise ValueError('Resolution input mismatch')
    mapping=resolution['account_ids'];predictions=[]
    ids=[i['id'] for i in inputs['items']]
    if len(set(ids))!=len(ids) or any(not re.fullmatch(r'[a-f0-9]{24}',i) for i in ids):raise ValueError('Invalid cohort IDs')
    if set(mapping)-set(ids):raise ValueError('Resolution contains unrelated IDs')
    if any(set(i)!={'id','company_name','company_domain'} for i in inputs['items']):raise ValueError('Company-only inputs required')
    output=Path(output_path)
    if output.exists():raise FileExistsError('Refuse to replace a completed benchmark')
    checkpoints=output.with_name(output.name+'.checkpoints')
    checkpoints.mkdir(mode=0o700,parents=True,exist_ok=True)
    identity={'input_sha256':sha(input_path),'resolution_sha256':sha(resolution_path),'reference_sha256':inputs['reference_sha256'],'commit':commit,'base_url':base_url,'mode':'actual_api'}
    protocol=checkpoints/'protocol.json'
    if protocol.exists():
        if read_json(protocol)!=identity:raise ValueError('Checkpoint protocol changed')
    else:write_private(protocol,identity)
    cookie=os.environ['KW_BENCHMARK_COOKIE'];csrf=os.environ['KW_BENCHMARK_CSRF']
    headers={'Cookie':cookie,'X-CSRF-Token':csrf,'Origin':base_url,'Accept':'application/json'}
    with httpx.Client(base_url=base_url,headers=headers,timeout=25,follow_redirects=False,trust_env=False) as client:
        for i in inputs['items']:
            ident=i['id'];checkpoint=checkpoints/(ident+'.json')
            if checkpoint.exists():
                saved=read_json(checkpoint)
                if saved.get('id')!=ident:raise ValueError('Checkpoint identity mismatch')
                predictions.append(saved);continue
            account=mapping.get(ident);started=time.monotonic()
            outcome={'id':ident,'rows':[],'state':'unresolved_company','retries':0}
            def call(method,path,**kwargs):
                for attempt in range(3):
                    try:
                        response=getattr(client,method)(path,**kwargs)
                        response.raise_for_status()
                        return response.json()
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code not in {429,500,502,503,504} or attempt==2:raise
                    except httpx.TransportError:
                        if attempt==2:raise
                    outcome['retries']+=1
                    time.sleep(.25*2**attempt)
            if isinstance(account,str) and re.fullmatch(r'legal_entity:[a-f0-9]{32}',account):
                try:
                    body={'request_key':'benchmark_'+ident+'_'+commit[:12],'count':1,'contacts_per_company':3,'title_ids':list(CONCEPTS),'only_new':False,'include_provisional':True,'account_ids':[account]}
                    rid=call('post','/v1/lead-requests',json=body)['id']
                    if not re.fullmatch(r'lead_request:[a-f0-9]{32}',rid):raise ValueError('Invalid request ID')
                    outcome['request_id']=rid
                    path='/v1/lead-requests/'+rid
                    status=call('post',path+'/advance')
                    for _ in range(20):
                        if status['state'] not in {'queued','running'}:break
                        status=call('post',path+'/advance')
                    if status['state']!='completed':raise RuntimeError('Bounded company selection incomplete')
                    research=status.get('research',{})
                    if research.get('state')=='not_requested':
                        research=call('post',path+'/research')
                    for _ in range(60):
                        if research.get('state') not in {'pending','running','queued','discovering'}:break
                        time.sleep(2);research=call('get',path+'/research')
                    outcome['state']=research.get('state','unknown')
                    if outcome['state'] in {'pending','running','queued','discovering'}:outcome['state']='partial_timeout'
                    outcome['live_discovery']=research.get('live_discovery',False)
                    outcome['research']=research
                    items=call('get',path+'/contacts')['items']
                    if not isinstance(items,list):raise ValueError('Invalid contacts payload')
                    outcome['rows']=items[:3]
                except (httpx.HTTPError,RuntimeError,ValueError,TypeError,KeyError) as exc:
                    outcome['state']='failed_api'
                    outcome['error_code']=type(exc).__name__
            outcome['duration_seconds']=round(time.monotonic()-started,6)
            write_private(checkpoint,outcome)
            predictions.append(outcome)
    if [x['id'] for x in predictions]!=ids:raise RuntimeError('Cohort denominator changed')
    write_private(output,{**identity,'predictions':predictions})
    return {'rows':len(predictions),'live_research_requests':sum(x.get('live_discovery') is True for x in predictions),'failed_accounts':sum(x['state']=='failed_api' for x in predictions)}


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
    field_stats={k:{'denominator':0,'top1_exact':0,'top3_exact':0,'returned_top1':0,'discovery_credit_eligible':k not in {'company_name','company_domain'}} for k in ORIGINAL}
    joint=joint3=email_joint=positive=0;direct=fall=0
    # Historical reference answers do not authenticate receipts or ownership.
    # These three acceptance counters stay unadjudicated until a trusted
    # independent evaluation verifies actual source and provider ledgers.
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
        # Untrusted CSV fields are never counted as independent assessments,
        # published telephone ownership, or usable company fallback.
    for st in field_stats.values():
        n=st['denominator'];st['target_60pct']=math.ceil(.6*n) if n else None;st['top1_exact_ci95']=wilson(st['top1_exact'],n)
    return {'mode':pred['mode'],'rows':len(labels['items']),'fields':field_stats,'joint_identity_role_profile_top1':joint,'joint_identity_role_profile_top3':joint3,'joint_email_top1':email_joint,'provider_reported_positive_exact':positive,'direct_phone_rows':direct,'fallback_rows':fall,'independent_contact_assessment_status':'NOT_ADJUDICATED','independent_current_truth_gate':'requires_private_adjudication_and_provider_receipts','benchmark_pass':False,'reason':'Historical agreement alone cannot establish independently reviewed current truth'}

def main():
    import argparse
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='command',required=True)
    a=sub.add_parser('prepare');a.add_argument('reference');a.add_argument('inputs');a.add_argument('labels');a.add_argument('--exclude');a.add_argument('--original',action='store_true')
    a=sub.add_parser('run');a.add_argument('inputs');a.add_argument('resolution');a.add_argument('predictions');a.add_argument('--commit',required=True);a.add_argument('--base-url',default='https://leads.komodoworks.com');a.add_argument('--local',action='store_true')
    a=sub.add_parser('freeze');a.add_argument('predictions');a.add_argument('receipt')
    a=sub.add_parser('evaluate');a.add_argument('predictions');a.add_argument('receipt');a.add_argument('labels')
    a=p.parse_args()
    if a.command=='prepare':result=prepare(a.reference,a.inputs,a.labels,a.exclude,original=a.original)
    elif a.command=='run':result=run(a.inputs,a.resolution,a.predictions,a.commit,a.base_url,local=a.local)
    elif a.command=='freeze':freeze(a.predictions,a.receipt);result={'frozen':True}
    else:result=evaluate(a.predictions,a.receipt,a.labels)
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
