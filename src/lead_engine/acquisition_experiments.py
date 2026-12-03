"""Private, isolated acquisition-stage benchmark using the actual worker.

Each variant receives a separate database copy, identical target inputs,
source policy manifests and a hash-pinned replay corpus. Human review is a
separate explicit step; no hidden labels enter research. This is a replay
experiment, not live provider accuracy or latency. Use independent live
acquisition experiments separately before claiming production performance.
"""
from pathlib import Path
import sqlite3,json,re,os,time,hashlib
from sqlalchemy import select,func
from .store import Store,entities,claims,key
from .demand import LeadRequest,submit,step,requests,results
from .contact_queue import register,request_wake,run_request,bindings,state
from .contact_review import accept
from .production_store import source_policies,jobs
from .contact_benchmark import read_json,write_private,sha
from .email_intelligence import project
from .contact_export import project_company
from .research_controls import METHODS,experiment_without,allow_fixture_dns
from contextlib import nullcontext
from dataclasses import asdict
from .titles import CONCEPTS
from .discovery_scope import clean_url
from .email_patterns import person_token

BASELINE={'pattern_analysis','candidate_generation','reverse_discovery','evidence_ranking'}
VARIANTS={'baseline_observed_only':BASELINE,'full':set(),**{'without_'+m:{m} for m in sorted(METHODS)}}
ACTOR='private-acquisition-benchmark'
def validate_manifest(obj,exclude=None):
    if set(obj)!={'cohort','items','max_jobs_per_wake','max_rounds'}:raise ValueError('Strict acquisition input contract; no labels')
    if not isinstance(obj['cohort'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,60}',obj['cohort']):raise ValueError('Invalid cohort')
    if type(obj['max_jobs_per_wake']) is not int or not 1<=obj['max_jobs_per_wake']<=200 or type(obj['max_rounds']) is not int or not 1<=obj['max_rounds']<=10:raise ValueError('Invalid experiment budget')
    rows=obj['items']
    if not isinstance(rows,list) or not 1<=len(rows)<=100:raise ValueError('Target budget')
    ids=set();companies=set()
    for r in rows:
        if set(r)!={'id','company_id','professional_name','title_ids'} or not isinstance(r['id'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',r['id']) or r['id'] in ids:raise ValueError('Target identifiers and professional name only')
        if not isinstance(r['company_id'],str) or not re.fullmatch(r'legal_entity:[a-f0-9]{32}',r['company_id']):raise ValueError('Canonical registry ID required')
        name=r['professional_name']
        if not isinstance(name,str) or not 3<=len(name)<=160 or re.search(r'[@<>\r\n]',name):raise ValueError('Invalid target name')
        if not isinstance(r['title_ids'],list) or not 1<=len(r['title_ids'])<=29 or not all(x in CONCEPTS for x in r['title_ids']):raise ValueError('Role selection required')
        ids.add(r['id']);companies.add(r['company_id'])
    if exclude and companies&{r['company_id'] for r in validate_manifest(exclude)}:raise ValueError('Company overlap across development and evaluation')
    return rows

def seed_check(path,manifest,cold):
    # Read-only inspection; never mutate the seed.
    uri=Path(path).resolve().as_uri()+'?mode=ro'
    with sqlite3.connect(uri,uri=True) as db:
        target={r['company_id'] for r in manifest['items']}
        known={r[0] for r in db.execute("SELECT id FROM entities WHERE kind='legal_entity'")}
        if not target<=known:raise ValueError('Seed missing target legal entity')
        if cold:
            if db.execute("SELECT count(*) FROM entities WHERE kind='person'").fetchone()[0]:raise ValueError('Cold seed contains professional data')
            if db.execute("SELECT count(*) FROM claims WHERE predicate NOT IN ('registry_observation','qualification_evidence')").fetchone()[0]:raise ValueError('Cold seed contains prior enrichment evidence')
            existing={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ('lead_requests','research_jobs','publisher_search_runs','publisher_candidates','professional_document_evidence','professional_source_bindings','email_domain_validation','company_email_pattern_receipts','email_enrichment_receipts','verification_results','verification_requests'):
                if table in existing and db.execute('SELECT count(*) FROM '+table).fetchone()[0]:raise ValueError('Cold seed has prior research state: '+table)
    # Hash the database file only after checking for uncheckpointed WAL.
    if Path(str(path)+'-wal').exists() and Path(str(path)+'-wal').stat().st_size:raise ValueError('Checkpoint private seed before freezing')
    return sha(path)

def copy_seed(source,dest):
    if dest.exists():raise FileExistsError('Refuse to replace an experiment DB')
    fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(fd)
    with sqlite3.connect(Path(source).resolve().as_uri()+'?mode=ro',uri=True) as a,sqlite3.connect(dest) as b:
        a.backup(b)

def initialize(root,manifest,cold_seed,*,warm_seed=None,exclude=None):
    validate_manifest(manifest,exclude)
    cold_sha=seed_check(cold_seed,manifest,True)
    warm_sha=seed_check(warm_seed,manifest,False) if warm_seed else None
    root=Path(root);root.mkdir(mode=0o700,parents=True,exist_ok=False)
    for name in VARIANTS:
        for mode in ('cold','warm') if warm_seed else ('cold',):
            seed=warm_seed if mode=='warm' and name!='without_graph_reuse' else cold_seed
            folder=root/(mode+'_'+name);folder.mkdir(mode=0o700)
            copy_seed(seed,folder/'graph.db')
    write_private(root/'manifest.json',manifest)
    write_private(root/'isolation.json',{'cold_seed_sha256':cold_sha,'warm_seed_sha256':warm_sha,'modes':['cold','warm'] if warm_seed else ['cold'],'method_variants':{k:sorted(v) for k,v in VARIANTS.items()},'mode':'hash_pinned_source_replay'})
    return root

def replay_fetcher(corpus_path):
    p=Path(corpus_path);obj=read_json(p)
    if set(obj)-{'search_responses','search_approval','reverse_approval','dns_responses'}!={'documents'} or not isinstance(obj['documents'],list) or len(obj['documents'])>2000:raise ValueError('Invalid replay corpus')
    documents={}
    for d in obj['documents']:
        if set(d)!={'url','file','sha256'}:raise ValueError('Replay document contract')
        url=clean_url(d['url']);path=(p.parent/d['file']).resolve()
        if not path.is_relative_to(p.parent.resolve()) or url in documents or not path.is_file() or path.stat().st_size>10_000_000:raise ValueError('Replay path or size')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=d['sha256']:raise ValueError('Replay content hash mismatch')
        documents[url]=data
    def fetch(policy,_):
        url=clean_url(policy['url'])
        if url not in documents:raise PermissionError('Document unavailable in frozen replay corpus')
        return documents[url],{'mode':'contract_fixture'}
    search_responses=obj.get('search_responses',{})
    if not isinstance(search_responses,dict) or len(search_responses)>2000:raise ValueError('Invalid replay search receipts')
    for key,urls in search_responses.items():
        if not re.fullmatch(r'[a-f0-9]{64}',key) or not isinstance(urls,list) or len(urls)>50 or any(clean_url(u)!=u for u in urls):raise ValueError('Invalid replay search receipt')
    def searcher(approval,query):
        digest=hashlib.sha256(query.encode()).hexdigest()
        if digest not in search_responses:raise PermissionError('No frozen search receipt')
        return search_responses[digest]
    from .publisher_discovery import Approval
    from .reverse_publisher_discovery import ReverseApproval
    search=Approval(**obj['search_approval']).validate() if obj.get('search_approval') else None
    reverse=None
    if obj.get('reverse_approval'):
        r=obj['reverse_approval']
        reverse=ReverseApproval(Approval(**r['search']),r['permission_ref'],r['max_per_wake']).validate()
    dns_data=obj.get('dns_responses',{})
    from .mail_routing import valid_domain
    if not isinstance(dns_data,dict) or len(dns_data)>500 or any(valid_domain(d)!=d or v not in {'mx','null_mx','nxdomain','blocked','timeout','implicit_a','no_route'} for d,v in dns_data.items()):raise ValueError('Invalid fixture DNS response')
    class FixtureResolver:
        def resolve(self,domain,rr):
            from types import SimpleNamespace
            import dns.resolver,dns.exception
            status=dns_data.get(domain)
            if status=='nxdomain':raise dns.resolver.NXDOMAIN()
            if status=='blocked' or status is None:raise PermissionError('No permitted frozen DNS receipt')
            if status=='timeout':raise dns.exception.Timeout()
            if rr=='MX' and status in {'mx','null_mx'}:return [SimpleNamespace(exchange='mx.'+domain+'.' if status=='mx' else '.')]
            if rr=='A' and status=='implicit_a':return [SimpleNamespace(address='192.0.2.1')]
            raise dns.resolver.NoAnswer()
    return fetch,search,reverse,searcher,FixtureResolver() if dns_data else None

def open_variant(root,mode,variant):
    if mode not in {'cold','warm'} or variant not in VARIANTS:raise ValueError('Invalid experiment variant')
    folder=Path(root)/(mode+'_'+variant)
    if not (folder/'graph.db').is_file():raise FileNotFoundError('Initialize isolated variant first')
    return folder,Store('sqlite:///'+str((folder/'graph.db').resolve()),create_schema=False)

def request_ids(store,manifest,variant,mode,*,existing_only=False):
    out={}
    for r in manifest['items']:
        body=LeadRequest(request_key='acq_'+hashlib.sha256((manifest['cohort']+variant+mode+r['id']).encode()).hexdigest()[:40],count=1,account_ids=[r['company_id']],only_new=False,title_ids=r['title_ids'],contacts_per_company=3)
        if existing_only:
            rid=key('lead_request',[ACTOR,body.request_key])
            with store.engine.connect() as c:
                stored=c.execute(select(requests).where(requests.c.id==rid,requests.c.actor==ACTOR)).mappings().one()
                if stored['request_json']!=body.model_dump_json() or stored['state']!='completed':raise ValueError('Benchmark request not ready to freeze')
        else:
            rid=submit(store,ACTOR,body);step(store,ACTOR,rid)
            request_wake(store,ACTOR,rid)
        out[r['id']]=(rid,body)
    return out

def live_protocol():
    """Freeze non-secret configuration for a comparable live matrix.
    
    All variants share the same configured capabilities; method switches
    disable execution, not configuration. Missing capabilities cannot be
    silently reported as a completed live ablation.
    """
    from .publisher_discovery import Approval
    from .reverse_publisher_discovery import ReverseApproval
    if os.environ.get('KW_LIVE_ACQUISITION_EXPERIMENT_APPROVED')!='1':raise PermissionError('Explicit live experiment approval required')
    if os.environ.get('KW_CONTACT_PROCESSING_APPROVED')!='1':raise PermissionError('Professional data processing approval required')
    search=Approval.from_env();reverse=ReverseApproval.from_env()
    if search is None:raise PermissionError('Live matrix requires approved publisher search')
    if reverse is None:raise PermissionError('Live matrix requires separately approved reverse search')
    if os.environ.get('KW_EMAIL_DNS_ENABLED')!='1':raise PermissionError('Live matrix requires enabled domain validation')
    from .email_intelligence import enabled
    if not enabled():raise PermissionError('Live matrix requires enabled enrichment')
    # Never hash or serialize API keys. Approval details are private; only the
    # fingerprint leaves this function. Credential rotations remain possible.
    configuration={'search':asdict(search),'reverse':asdict(reverse),
        'settings':{k:os.environ.get(k) for k in (
            'KW_EMAIL_DNS_ENABLED','KW_EMAIL_DNS_RESOLVERS','KW_EMAIL_DNS_POLICY_SIGNALS',
            'KW_EMAIL_INTELLIGENCE_ENABLED','KW_EMAIL_CANDIDATE_LIMIT','KW_EMAIL_RANK_WEIGHTS',
            'KW_COLLECTION_PARALLELISM','KW_PDF_OCR_ENABLED')}}
    digest=hashlib.sha256(json.dumps(configuration,sort_keys=True).encode()).hexdigest()
    return search,reverse,digest

def advance(root,mode,variant,corpus_path,approvals,review_ids=(),*,live=False):
    manifest=read_json(Path(root)/'manifest.json');validate_manifest(manifest)
    folder,store=open_variant(root,mode,variant)
    if (folder/'predictions.json').exists():raise PermissionError('Frozen experiment cannot be advanced')
    rounds=sorted(folder.glob('round-*.json'))
    if len(rounds)>=manifest['max_rounds']:raise PermissionError('Round budget exhausted')
    if live and os.environ.get('KW_LIVE_ACQUISITION_EXPERIMENT_APPROVED')!='1':raise PermissionError('Explicit live experiment approval required')
    execution_mode='live_acquisition' if live else 'source_replay'
    corpus_digest=sha(corpus_path)
    if rounds and read_json(rounds[0])['corpus_sha256']!=corpus_digest:raise PermissionError('Corpus changed between rounds')
    if rounds and read_json(rounds[0])['mode']!=execution_mode:raise PermissionError('Cannot mix live and replay rounds')
    if live:
        # No fallback to replay and no live provider call without the normal
        # source policy, search budget, processing approval and credentials.
        config=read_json(corpus_path)
        if config!={'mode':'live_acquisition'}:raise ValueError('Live manifest must not contain replay evidence')
        search,reverse,protocol_sha=live_protocol()
        fetcher=searcher=dns_resolver=None
    else:
        fetcher,search,reverse,searcher,dns_resolver=replay_fetcher(corpus_path)
        protocol_sha=corpus_digest
    if rounds and any(read_json(p).get('protocol_sha256')!=protocol_sha for p in rounds):
        raise PermissionError('Research protocol changed between rounds')
    company_ids={x['company_id'] for x in manifest['items']}
    approvals_digest=hashlib.sha256(json.dumps(approvals,sort_keys=True).encode()).hexdigest()
    if rounds and read_json(rounds[0])['approvals_sha256']!=approvals_digest:raise PermissionError('Approval plan changed between rounds')
    started=time.monotonic();registered=0;deferred=0;reviewed=0
    with experiment_without(VARIANTS[variant]), (nullcontext() if live else allow_fixture_dns()):
        # A human reviewer may accept only pending evidence already produced
        # inside this variant; a hidden answer list is not an allowed input.
        for ident in review_ids:
            with store.engine.connect() as c:
                r=c.execute(select(claims).where(claims.c.id==ident,claims.c.status=='pending')).mappings().one()
                if (r['object_id'] or r['subject_id']) not in company_ids:raise PermissionError('Review outside cohort')
            accept(store,ident,ACTOR);reviewed+=1
        for approval in approvals:
            if approval['company_id'] not in company_ids:raise PermissionError('Approval outside cohort')
            with store.engine.connect() as c:
                prior=c.execute(select(source_policies.c.id).where(source_policies.c.source_id==approval['source_id'],source_policies.c.version==approval['version'])).first()
            if prior:continue
            try:register(store,approval,defer_prerequisites=True);registered+=1
            except PermissionError:deferred+=1
        reqs=request_ids(store,manifest,variant,mode);summary={}
        timings={}
        for ident,(rid,body) in reqs.items():
            begin=time.monotonic()
            summary[ident]=run_request(store,rid,fetcher=fetcher,max_jobs=manifest['max_jobs_per_wake'],search_approval=search,searcher=searcher,reverse_approval=reverse,reverse_searcher=searcher,dns_resolver=dns_resolver)
            timings[ident]=round(time.monotonic()-begin,6)
    receipt={'round':len(rounds)+1,'corpus_sha256':corpus_digest,'protocol_sha256':protocol_sha,'approvals_sha256':approvals_digest,'registered_sources':registered,'deferred_sources':deferred,'reviewed_claims':reviewed,'elapsed_seconds':round(time.monotonic()-started,6),'external_cost_cents':None if live else 0,'mode':execution_mode,'requests':summary,'worker_seconds_by_target':timings}
    write_private(folder/('round-%02d.json'%receipt['round']),receipt)
    store.engine.dispose()
    return receipt

def freeze(root,mode,variant):
    manifest=read_json(Path(root)/'manifest.json');folder,store=open_variant(root,mode,variant)
    if not list(folder.glob('round-*.json')):raise ValueError('No acquisition rounds executed')
    mode_receipts=[read_json(p) for p in sorted(folder.glob('round-*.json'))]
    execution_mode=mode_receipts[0]['mode']
    if execution_mode not in {'source_replay','live_acquisition'} or any(r['mode']!=execution_mode for r in mode_receipts):raise ValueError('Mixed or invalid experiment modes')
    rows=[]
    with experiment_without(VARIANTS[variant]), (allow_fixture_dns() if execution_mode=='source_replay' else nullcontext()):
        reqs=request_ids(store,manifest,variant,mode,existing_only=True)
        with store.engine.connect() as c:
            for r in manifest['items']:
                rid,body=reqs[r['id']]
                st=state(store,rid);start=time.monotonic()
                candidates=[]
                if variant=='baseline_observed_only':
                    items=project_company(store,c,r['company_id'],body,rid,enhanced=False)
                    matched=[p for p in items if p['contact_display_name'] and person_token(p['contact_display_name'])==person_token(r['professional_name'])]
                    if len(matched)==1 and matched[0]['contact_email_address']:
                        x=matched[0];ev=json.loads(x['field_evidence_refs'])
                        candidates=[{'email':x['contact_email_address'],'status':'observed','classification':'legacy_observed_only','domain_evidence':[ev['company_domain']] if 'company_domain' in ev else [],'evidence':[ev['contact_email_address']] if 'contact_email_address' in ev else [],'mailbox_verification':'NOT_CHECKED','domain_validation':{'status':'NOT_CHECKED','mode':'legacy'}}]
                else:
                    p=project(store,c,r['company_id'],body)
                    matched=[x for x in p['people'] if person_token(x['professional_name'])==person_token(r['professional_name'])]
                    if len(matched)==1:candidates=matched[0]['ranked_candidates']
                worker_times=[x.get('worker_seconds_by_target',{}).get(r['id']) for x in mode_receipts]
                rows.append({'id':r['id'],'ranked_candidates':candidates,'research_state':st['state'],
                             'duration_seconds':round(sum(worker_times),6) if all(isinstance(t,(int,float)) for t in worker_times) else None,
                             'cost_cents':0 if execution_mode=='source_replay' else None,
                             'projection_seconds':round(time.monotonic()-start,6)})
    out={'cohort':manifest['cohort'],'mode':execution_mode,'start_condition':mode,'experiment':variant,'disabled_methods':sorted(VARIANTS[variant]),'input_sha256':sha(Path(root)/'manifest.json'),'items':rows,'round_receipts':[{'file':p.name,'sha256':sha(p)} for p in sorted(folder.glob('round-*.json'))]}
    write_private(folder/'predictions.json',out);write_private(folder/'freeze.json',{'predictions_sha256':sha(folder/'predictions.json')})
    store.engine.dispose();return out

def main():
    import argparse
    p=argparse.ArgumentParser(description='Private isolated acquisition-stage source-replay experiment')
    sub=p.add_subparsers(dest='command',required=True)
    i=sub.add_parser('init');i.add_argument('root');i.add_argument('manifest');i.add_argument('cold_seed');i.add_argument('--warm-seed');i.add_argument('--exclude')
    a=sub.add_parser('advance');a.add_argument('root');a.add_argument('mode');a.add_argument('variant');a.add_argument('corpus');a.add_argument('approvals');a.add_argument('--review-ids');a.add_argument('--live',action='store_true')
    f=sub.add_parser('freeze');f.add_argument('root');f.add_argument('mode');f.add_argument('variant')
    report=sub.add_parser('report');report.add_argument('root');report.add_argument('truth');report.add_argument('output')
    args=p.parse_args()
    if args.command=='init':initialize(args.root,read_json(args.manifest),args.cold_seed,warm_seed=args.warm_seed,exclude=read_json(args.exclude) if args.exclude else None)
    elif args.command=='advance':
        r=advance(args.root,args.mode,args.variant,args.corpus,read_json(args.approvals),read_json(args.review_ids) if args.review_ids else [],live=args.live)
        print(json.dumps({k:v for k,v in r.items() if k!='requests'}))
    elif args.command=='freeze':
        r=freeze(args.root,args.mode,args.variant);print(json.dumps({'mode':r['mode'],'targets':len(r['items']),'experiment':r['experiment']}))
    else:
        from .acquisition_report import compare
        result=compare(args.root,args.truth)
        write_private(args.output,result)
        print(json.dumps({'execution_mode':result['execution_mode'],'cohort':result['cohort'],'start_conditions':list(result['conditions'])}))
if __name__=='__main__':main()
