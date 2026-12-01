"""Finite operator invocation; reuse existing approved-source worker, never poll idle."""
import argparse,json
from .store import Store
from .demand import status,step

def main():
    p=argparse.ArgumentParser(description='Advance a stored request without an open browser')
    p.add_argument('--actor',required=True)
    p.add_argument('--request',required=True)
    p.add_argument('--max-steps',type=int,default=125)
    args=p.parse_args()
    if not 1<=args.max_steps<=125:raise ValueError('Invalid step budget')
    store=Store(create_schema=False)
    for _ in range(args.max_steps):
        r=status(store,args.actor,args.request)
        if r['state'] not in {'queued','running'}:break
        step(store,args.actor,args.request)
    r=status(store,args.actor,args.request)
    print(json.dumps({k:v for k,v in r.items() if k not in {'qualified','provisional'}}))
if __name__=='__main__':main()
