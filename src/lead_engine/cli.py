from __future__ import annotations
import argparse,json,sys
from pathlib import Path
from sqlalchemy import select,func
from .store import Store, entities, claims, sources, snapshots, runs, digest
from .ingestion import import_cro,import_filings,sha_file
from .qualification import assessment_for
from .graph import project,export_graph,company_neighbors
from .verification import verify_address
from .workflow import contact_research, lead_report
from .benchmark import evaluate_files

def main(argv=None):
    p=argparse.ArgumentParser(description='Private, local-first evidence intelligence engine');p.add_argument('--db');sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('init');sub.add_parser('stats');sub.add_parser('corpus')
    for cmd in ('import-cro','import-filings'):
        s=sub.add_parser(cmd);s.add_argument('path',type=Path)
    s=sub.add_parser('resolve');s.add_argument('name')
    s=sub.add_parser('assess');s.add_argument('entity_id')
    s=sub.add_parser('approve-local-source');s.add_argument('id');s.add_argument('publisher');s.add_argument('url');s.add_argument('--origin-family',required=True)
    s=sub.add_parser('add-evidence');s.add_argument('entity_id');s.add_argument('source_id');s.add_argument('file',type=Path);s.add_argument('locator');s.add_argument('value',type=Path,help='JSON file with financial evidence fields')
    s=sub.add_parser('recognition-import',help='Parse a saved award/list page and attach recognition claims');s.add_argument('source_id');s.add_argument('file',type=Path);s.add_argument('base_url');s.add_argument('--list-id',required=True);s.add_argument('--year',type=int,required=True)
    s=sub.add_parser('resolve-website',help='Verify saved pages of one candidate domain against a CRO entity');s.add_argument('entity_id');s.add_argument('source_id');s.add_argument('domain');s.add_argument('pages',type=Path,nargs='+');s.add_argument('--address-token',action='append',default=[])
    s=sub.add_parser('review');s.add_argument('claim_id');s.add_argument('decision',choices=['accepted','rejected','retracted'])
    s=sub.add_parser('suppress');s.add_argument('entity_id');s.add_argument('reason')
    s=sub.add_parser('graph');s.add_argument('path',type=Path);s.add_argument('--root');s.add_argument('--limit',type=int,default=5000)
    s=sub.add_parser('neighbors');s.add_argument('entity_id')
    s=sub.add_parser('entity');s.add_argument('kind',choices=['legal_entity','trading_business','buying_account','person','site','technology']);s.add_argument('native_id');s.add_argument('label')
    s=sub.add_parser('claim');s.add_argument('entity_id');s.add_argument('predicate');s.add_argument('source_id');s.add_argument('file',type=Path);s.add_argument('locator');s.add_argument('value',type=Path);s.add_argument('--object-id')
    s=sub.add_parser('contact-research');s.add_argument('manifest',type=Path);s.add_argument('--approve-named-contact',action='store_true')
    s=sub.add_parser('report');s.add_argument('--limit',type=int,default=100)
    s=sub.add_parser('benchmark');s.add_argument('candidates',type=Path);s.add_argument('labels',type=Path)
    s=sub.add_parser('verify');s.add_argument('email');s.add_argument('--dns',action='store_true',help='Explicitly enable live domain DNS, never mailbox probing')
    a=p.parse_args(argv);result={}
    if a.command=='benchmark':
        print(json.dumps(evaluate_files(a.candidates,a.labels),indent=2));return 0
    store=Store(a.db)
    if a.command=='import-cro':result=import_cro(store,a.path)
    elif a.command=='import-filings':result=import_filings(store,a.path)
    elif a.command=='verify':result=verify_address(a.email,allow_dns=a.dns)
    elif a.command=='contact-research':
        payload=json.loads(a.manifest.read_text(encoding='utf-8'));result=contact_research(store,**payload,approved=a.approve_named_contact)
    else:
        with store.engine.begin() as c:
            if a.command=='init':result={'initialized':True,'dialect':store.engine.dialect.name}
            elif a.command=='stats':result={t.name:c.execute(select(func.count()).select_from(t)).scalar_one() for t in (entities,claims,sources,snapshots,runs)}
            elif a.command=='corpus':
                from .corpus import corpus_state;result=corpus_state(c)
            elif a.command=='entity':result={'entity_id':store.entity(c,a.kind,a.native_id,a.label)}
            elif a.command=='claim':
                snap=store.snapshot(c,a.source_id,sha_file(a.file));ident=store.claim(c,a.entity_id,a.predicate,json.loads(a.value.read_text(encoding='utf-8')),snap,a.locator,object_id=a.object_id);result={'claim_id':ident,'status':'pending'}
            elif a.command=='report':result=lead_report(store,c,a.limit)
            elif a.command=='resolve':result=store.resolve(c,a.name)
            elif a.command=='assess':result=assessment_for(store,c,a.entity_id)
            elif a.command=='approve-local-source':
                store.source(c,a.id,a.publisher,a.url,True,a.origin_family);result={'source_id':a.id,'local_import_only':True}
            elif a.command=='add-evidence':
                from .evidence_intake import validate;record=validate(json.loads(a.value.read_text(encoding='utf-8')))
                snap=store.snapshot(c,a.source_id,sha_file(a.file));ident=store.claim(c,a.entity_id,'qualification_evidence',record,snap,a.locator);result={'claim_id':ident,'status':'pending'}
            elif a.command=='recognition-import':
                from .recognition import parse_list,resolve_entries
                raw=a.file.read_bytes();snap=store.snapshot(c,a.source_id,sha_file(a.file))
                stats,review=resolve_entries(store,c,parse_list(raw,a.base_url),snap,list_id=a.list_id,year=a.year);result={**stats,'review':review}
            elif a.command=='resolve-website':
                from .site_identity import verify_site,record_website
                e=c.execute(select(entities).where(entities.c.id==a.entity_id)).mappings().one()
                cro=e['native_id'].removeprefix('CRO:') if (e['native_id'] or '').startswith('CRO:') else None
                pages=[(f'https://{a.domain}/{p.name}',p.read_bytes()) for p in a.pages]
                check=verify_site(pages,e['label'],cro_number=cro,address_tokens=a.address_token)
                import hashlib;snap=store.snapshot(c,a.source_id,hashlib.sha256(b''.join(r for _,r in pages)).hexdigest())
                result={**check,'claim_id':record_website(store,c,a.entity_id,a.domain,check,snap)}
            elif a.command=='review':store.review(c,a.claim_id,a.decision);result={'claim_id':a.claim_id,'status':a.decision}
            elif a.command=='suppress':store.suppress(c,a.entity_id,a.reason);result={'status':'suppressed'}
            elif a.command=='graph':
                g=project(store,c,a.root,a.limit);export_graph(g,a.path);result={'nodes':g.number_of_nodes(),'edges':g.number_of_edges(),'truncated':g.graph['truncated'],'path':str(a.path)}
            elif a.command=='neighbors':result=company_neighbors(store,c,a.entity_id)
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0
if __name__=='__main__':raise SystemExit(main())
