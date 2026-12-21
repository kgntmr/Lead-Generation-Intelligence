"""Portable bounded Studio commands; no graph credentials or contact collection."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from . import studio_model as model, studio_web as web
from .discovery_scope import clean_url
from .contact_benchmark import write_private

def read_rows(path):
    if path.stat().st_size>32768:raise ValueError('Input too large')
    value=json.loads(path.read_text())
    fields={'candidate','employees_low','employees_high','revenue_low','revenue_high'}
    if not isinstance(value,list) or not 1<=len(value)<=model.MAX_COMPANIES or any(
        not isinstance(row,dict) or set(row)!=fields for row in value):
        raise ValueError('Use only opaque IDs and company numeric bounds')
    return value

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    assess=commands.add_parser('assess')
    assess.add_argument('provider')
    assess.add_argument('input',type=Path)
    assess.add_argument('output',type=Path)
    bench=commands.add_parser('benchmark')
    bench.add_argument('provider')
    bench.add_argument('output',type=Path)
    domain=commands.add_parser('domain')
    domain.add_argument('domain')
    domain.add_argument('output',type=Path)
    pdf=commands.add_parser('pdf')
    pdf.add_argument('input',type=Path)
    pdf.add_argument('source')
    pdf.add_argument('company')
    pdf.add_argument('output',type=Path)
    history=commands.add_parser('reacher-history')
    history.add_argument('input',type=Path)
    history.add_argument('output',type=Path)
    comparison=commands.add_parser('adaptive-compare')
    comparison.add_argument('labels',type=Path)
    comparison.add_argument('first',type=Path)
    comparison.add_argument('second',type=Path)
    comparison.add_argument('output',type=Path)
    args=parser.parse_args()
    try:
        if args.command=='adaptive-compare':
            from .studio_adaptive_benchmark import compare
            files=(args.labels,args.first,args.second)
            if any(f.stat().st_size>2*1024*1024 for f in files):raise ValueError('Comparison input limit')
            labels,first,second=(json.loads(f.read_text()) for f in files)
            receipt=compare(labels,[first,second])
        elif args.command=='reacher-history':
            from .studio_p3 import history_report
            if args.input.stat().st_size>65536:raise ValueError('History limit')
            prior=json.loads(args.input.read_text())
            receipt=history_report([{k:v for k,v in row.items() if k!='freshness'} for row in prior['receipts']],truncated=prior['truncated'])
            receipt['source']='operator_supplied_local_history'
        elif args.command=='domain':
            from .mail_routing import check, valid_domain
            if not valid_domain(args.domain):raise ValueError('Valid business domain required')
            receipt=check(args.domain,enabled=True,retries=0)|{'mailbox':'NOT_CHECKED'}
        elif args.command=='pdf':
            if clean_url(args.source)!=args.source or not web.COMPANY_NAME.fullmatch(args.company):
                raise ValueError('Valid reviewed company source required')
            if args.input.stat().st_size>web.MAX_PAGE:raise ValueError('Document limit')
            from .document_sandbox import protect_worker_memory
            protect_worker_memory()
            receipt={'facts':web.extract_pdf(args.input.read_bytes(),args.source,args.company),
                     'processed_at':datetime.now(timezone.utc).isoformat(),'source_supplied_by_operator':True}
        else:
            p=model.providers(local=True).get(args.provider)
            if p is None:raise ValueError('Provider not configured')
            rows=read_rows(args.input) if args.command=='assess' else model.benchmark()
            receipt=model.evaluate(p,rows,'qualification')
        write_private(args.output,receipt)
    except Exception:
        parser.exit(1,'Studio run unavailable or input rejected\n')

if __name__=='__main__':main()
