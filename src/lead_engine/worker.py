"""Operator-only worker, no automatic live activation."""
import argparse, json, os, time
from datetime import datetime
from sqlalchemy import select, update, insert
from .store import sources, key
from .production_store import source_policies, utcnow
from .acquisition import validate_policy, checked_url
from .store import Store
from .acquisition import RuntimePolicy, run_job
from .production_store import schedule,lease

def tick(store,policy):
    if not policy.live:return 'disabled'
    with store.engine.begin() as c:
        schedule(c);job=lease(c)
    return run_job(store,job,policy) if job else 'idle'

def approve_source(store, manifest, runtime):
    """Explicit local operator action. Exact URL; approval is not inferred from registry inclusion."""
    required={'source_id','publisher','url','adapter','version','approved_by','licence','purpose','allowed_fields','expires_at','interval_seconds'}
    if set(manifest)!=required:raise ValueError('Source manifest fields differ from contract')
    if type(manifest['version']) is not int or manifest['version']<1:raise ValueError('Invalid source version')
    if not isinstance(manifest['allowed_fields'],list):raise ValueError('Invalid fields')
    expires=datetime.fromisoformat(manifest['expires_at'])
    if expires.tzinfo is None:raise ValueError('Timezone required')
    p={k:v for k,v in manifest.items() if k!='publisher'};p.update(id=key('policy',[p['source_id'],p['version']]),allowed_fields=json.dumps(p['allowed_fields']),expires_at=expires,enabled=True,next_due=utcnow())
    validate_policy(p,runtime);checked_url(p['url'])
    with store.engine.begin() as c:
        q=select(sources).where(sources.c.id==p['source_id'])
        if c.dialect.name=='postgresql':q=q.with_for_update()
        existing=c.execute(q).mappings().first()
        if existing and existing['url']!=p['url']:raise ValueError('Use a new source ID for a different URL')
        if not existing:store.source(c,p['source_id'],manifest['publisher'],p['url'],True)
        elif not existing['approved_local']:raise PermissionError('Source is not approved for snapshot intake')
        old=c.execute(select(source_policies.c.version).where(source_policies.c.source_id==p['source_id'])).scalars().all()
        if old and p['version']<=max(old):raise ValueError('Source policy version must increase')
        c.execute(update(source_policies).where(source_policies.c.source_id==p['source_id']).values(enabled=False))
        c.execute(insert(source_policies).values(**p))
    return p['id']


def main():
    p=argparse.ArgumentParser();p.add_argument('--policy',required=True);p.add_argument('--once',action='store_true');p.add_argument('--approve-source',help='Explicit private approval manifest');args=p.parse_args()
    policy=RuntimePolicy.load(args.policy);store=Store(create_schema=False)
    if args.approve_source:
        with open(args.approve_source,encoding='utf-8') as f: print(approve_source(store,json.load(f),policy))
        return
    if not policy.live:return
    if store.engine.dialect.name!='postgresql':raise RuntimeError('Live worker requires migrated PostgreSQL')
    while True:
        outcome=tick(store,policy)
        if args.once:return
        time.sleep(2 if outcome=='completed' else 15)

if __name__=='__main__':main()
