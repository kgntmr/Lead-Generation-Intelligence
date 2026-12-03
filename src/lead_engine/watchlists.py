"""Explicit, expiring business-role subscriptions; finite check-now / due runs."""
from datetime import datetime,timedelta,timezone
import json
from sqlalchemy import Table,Column,String,Text,Integer,DateTime,ForeignKey,select,update,delete
from .store import m,key,now
from .demand import requests,results,find_request,LeadRequest,submit,step,lock
from .production_store import utcnow,aware
from .contact_queue import request_wake

subscriptions=Table('professional_watchlists',m,
    Column('id',String(80),primary_key=True),Column('actor',String(200),nullable=False),
    Column('base_request',ForeignKey('lead_requests.id'),nullable=False),
    Column('scope_json',Text,nullable=False),Column('state',String(20),nullable=False),
    Column('interval_days',Integer,nullable=False),Column('expires_at',DateTime(timezone=True),nullable=False),
    Column('next_due',DateTime(timezone=True)),Column('last_request',String(80)),
    Column('created_at',DateTime(timezone=True),nullable=False))

def create(store,actor,base_request,account_ids,person_id=None,*,interval_days=0,lifetime_days=60):
    if not 1<=len(account_ids)<=100 or type(interval_days) is not int or interval_days not in (0,7,14,30) or not 1<=lifetime_days<=90:raise ValueError('Invalid watch scope')
    with store.engine.begin() as c:
        lock(c,actor);base=find_request(c,actor,base_request)
        allowed=set(c.execute(select(results.c.entity_id).where(results.c.request_id==base_request)).scalars())
        if not set(account_ids)<=allowed or any(store.blocked(c,x) for x in account_ids):raise PermissionError('Accounts must belong to the selected request')
        if person_id and (len(account_ids)!=1 or store.blocked(c,person_id,account_ids[0])):raise ValueError('Professional watch requires one unsuppressed account')
        scope={'account_ids':sorted(set(account_ids)),'person_id':person_id}
        ident=key('watch',[actor,base_request,scope,interval_days,lifetime_days])
        prior=c.execute(select(subscriptions.c.id).where(subscriptions.c.id==ident)).scalar_one_or_none()
        if prior:return ident
        c.execute(subscriptions.insert().values(id=ident,actor=actor,base_request=base_request,scope_json=json.dumps(scope),state='enabled',interval_days=interval_days,expires_at=utcnow()+timedelta(days=lifetime_days),next_due=utcnow()+timedelta(days=interval_days) if interval_days else None,created_at=utcnow()))
        return ident

def list_watches(store,actor):
    with store.engine.connect() as c:
        out=[]
        for r in c.execute(select(subscriptions).where(subscriptions.c.actor==actor).order_by(subscriptions.c.created_at.desc()).limit(100)).mappings():
            item=dict(r);scope=json.loads(r['scope_json'])
            # Do not expose suppressed subject identifiers in saved schedules.
            if any(store.blocked(c,x) for x in scope['account_ids']) or (scope.get('person_id') and store.blocked(c,scope['person_id'],*scope['account_ids'])):
                item['scope_json']=json.dumps({'account_ids':[],'person_id':None})
                if item['state']!='cancelled':item['state']='suppressed'
            out.append(item)
        return out
def get(c,actor,ident):
    row=c.execute(select(subscriptions).where(subscriptions.c.actor==actor,subscriptions.c.id==ident)).mappings().first()
    if not row:raise KeyError('Watch unavailable')
    return dict(row)
def pause(store,actor,ident):
    with store.engine.begin() as c:
        lock(c,actor);watch=get(c,actor,ident)
        if watch['state']=='cancelled':raise PermissionError('Watch cancelled')
        c.execute(update(subscriptions).where(subscriptions.c.id==ident).values(state='paused',next_due=None))
def stop(store,actor,ident):
    """Disable future checks before asking the existing worker to cancel.
    Return only the owned last request ID; no professional data.
    """
    with store.engine.begin() as c:
        lock(c,actor);watch=get(c,actor,ident)
        c.execute(update(subscriptions).where(subscriptions.c.id==ident).values(state='cancelled',next_due=None))
        return watch['last_request']

def remove(store,actor,ident):
    """Delete the schedule, not the underlying independently reviewed graph.
    Active work must be fenced/cancelled through the ordinary worker path.
    """
    from .contact_queue import wakes,jobs,tasks
    with store.engine.begin() as c:
        lock(c,actor);watch=get(c,actor,ident)
        if watch['state']!='cancelled':raise PermissionError('Cancel watch before deletion')
        rid=watch['last_request']
        if rid:
            current=c.execute(select(wakes.c.state).where(wakes.c.request_id==rid)).scalar_one_or_none()
            if current in {'pending','discovering'}:raise PermissionError('Cancel active research before deletion')
            if c.execute(select(jobs.c.id).join(tasks,tasks.c.job_id==jobs.c.id).where(tasks.c.request_id==rid,jobs.c.state.in_(['queued','running'])).limit(1)).first():raise PermissionError('Cancel active research before deletion')
        c.execute(delete(subscriptions).where(subscriptions.c.id==ident,subscriptions.c.actor==actor))

def check_now(store,actor,ident,request_key):
    with store.engine.connect() as c:
        watch=get(c,actor,ident)
        if watch['state']!='enabled' or aware(watch['expires_at'])<=utcnow():raise PermissionError('Watch not active')
        base=find_request(c,actor,watch['base_request']);scope=json.loads(watch['scope_json'])
        ids=[x for x in scope['account_ids'] if not store.blocked(c,x)]
        if not ids:raise PermissionError('No unsuppressed accounts')
        if scope.get('person_id') and store.blocked(c,scope['person_id'],ids[0]):raise PermissionError('Professional suppressed')
    body=LeadRequest.model_validate({**LeadRequest.model_validate_json(base['request_json']).model_dump(),'account_ids':ids,'person_id':scope.get('person_id'),'only_new':False,'request_key':key('watchrun',[ident,request_key]).replace(':','_'),'count':len(ids),'include_provisional':True,'query':''})
    # Explicit account scope from the saved watch; no unrelated discovery.
    rid=submit(store,actor,body);step(store,actor,rid)
    # The watch status check, wake creation and last-request association
    # are committed under the same owner lock. Pause/cancel cannot race
    # between these three actions.
    request_wake(store,actor,rid,watch_id=ident)
    return rid

def due(store,dispatch,limit=20):
    """Finite operator/cron invocation, only subscriptions explicitly scheduled."""
    if not 1<=limit<=20:raise ValueError('Invalid watch budget')
    with store.engine.connect() as c:
        rows=list(c.execute(select(subscriptions).where(subscriptions.c.state=='enabled',subscriptions.c.interval_days>0,subscriptions.c.expires_at>utcnow(),subscriptions.c.next_due<=utcnow()).order_by(subscriptions.c.next_due).limit(limit)).mappings())
    out=[]
    for r in rows:
        try:
            rid=check_now(store,r['actor'],r['id'],aware(r['next_due']).isoformat());dispatch(rid)
            out.append({'watch':r['id'],'request':rid,'state':'dispatched'})
        except Exception as exc:out.append({'watch':r['id'],'state':'blocked','reason':type(exc).__name__})
    return out

def main():
    import argparse
    from .store import Store
    from .wake import dispatch
    p=argparse.ArgumentParser();p.add_argument('--due',action='store_true');args=p.parse_args()
    if not args.due:raise ValueError('Explicit finite due check required')
    print(json.dumps(due(Store(create_schema=False),dispatch)))
if __name__=='__main__':main()
