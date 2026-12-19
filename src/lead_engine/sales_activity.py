"""Private, append-only outreach accountability and manager feedback."""
from datetime import datetime, timezone, timedelta
from fastapi import Depends, HTTPException, Query
from sqlalchemy import select, func, and_, or_, exists, literal
from . import sales_store as s
from .store import key, now

METHODS=('call','email','meeting','other','note','legacy')
PERIODS={'24h':1,'7d':7,'30d':30}

def is_owner(u):return 'owner' in u['roles']
def actor_scope(u):return True if is_owner(u) else s.activities.c.actor==u['sub']
def account_scope(u):
    return True if is_owner(u) else and_(s.accounts.c.active.is_(True),s.accounts.c.approved.is_(True),s.accounts.c.assignee==u['sub'])
def not_blocked(col):return ~col.in_(select(s.blocks.c.id))
def cutoff(period):
    return (datetime.now(timezone.utc)-timedelta(days=PERIODS[period])).isoformat(timespec='seconds')
def completion_method():return func.coalesce(s.outreach.c.method,'legacy')
def event_scope(u):return and_(actor_scope(u),account_scope(u))

def feedback_for(c,ids):
    result={i:[] for i in ids}
    if ids:
        rows=c.execute(select(s.feedback).where(s.feedback.c.activity_id.in_(ids)).order_by(s.feedback.c.at,s.feedback.c.id)).mappings()
        for row in rows:
            result[row['activity_id']].append({'id':row['id'],'note':row['note'],'at':row['at'],'author':'Owner'})
    return result

def base_events(u):
    # Join only named identity metadata, never contact values or raw research.
    a=s.activities
    r=s.reads.alias('viewer_read')
    return select(a.c.id,a.c.account_id,a.c.actor,a.c.kind,a.c.outcome,a.c.note,a.c.at,
        s.accounts.c.label.label('company'),s.accounts.c.active,s.accounts.c.assignee,s.accounts.c.approved,
        s.members.c.label.label('actor_label'),s.contacts.c.name.label('contact_name'),
        s.outreach.c.method,s.outreach.c.task_id,r.c.at.label('read_at'),
        s.accounts.c.id.in_(select(s.blocks.c.id)).label('blocked')).select_from(
        a.join(s.accounts,a.c.account_id==s.accounts.c.id)
        .outerjoin(s.members,a.c.actor==s.members.c.subject)
        .outerjoin(s.contacts,a.c.contact_id==s.contacts.c.id)
        .outerjoin(s.outreach,a.c.id==s.outreach.c.activity_id)
        .outerjoin(r,and_(a.c.id==r.c.activity_id,r.c.reviewer==u['sub']))).where(event_scope(u)),r

def project_events(c,u,rows):
    rows=list(rows)
    feedback=feedback_for(c,[x['id'] for x in rows])
    out=[]
    for row in rows:
        method=row['method'] or ('legacy' if row['kind']=='contact' else None)
        out.append({k:row[k] for k in ('id','account_id','actor','kind','outcome','note','at','company','contact_name','task_id')}|{
            'employee':row['actor_label'] or ('Owner' if row['actor']==u['sub'] and is_owner(u) else 'Former or other account'),
            'method':method,
            'status':'done' if method in ('call','email','meeting','other') else 'recorded',
            'unread':row['read_at'] is None if is_owner(u) else None,
            'can_open':bool(row['active'] and (is_owner(u) or (row['approved'] and not row['blocked'] and row['assignee']==u['sub']))),
            'feedback':feedback[row['id']]})
    return out

def history(c,u,account_id):
    q,_=base_events(u)
    rows=c.execute(q.where(s.activities.c.account_id==account_id).order_by(s.activities.c.at.desc(),s.activities.c.id.desc()).limit(100)).mappings()
    return project_events(c,u,rows)

def metrics(c,u,period,actor):
    # Period is a rolling interval, not a purported local-calendar count.
    a=s.activities
    q=select(a.c.actor,completion_method().label('method'),a.c.outcome,func.count().label('n')).select_from(
        a.join(s.accounts,a.c.account_id==s.accounts.c.id).outerjoin(s.outreach,a.c.id==s.outreach.c.activity_id)
    ).where(event_scope(u),a.c.kind=='contact',a.c.at>=cutoff(period))
    if actor:q=q.where(a.c.actor==actor)
    rows=c.execute(q.group_by(a.c.actor,completion_method(),a.c.outcome)).mappings()
    def zero():return {'calls':0,'emails':0,'meetings':0,'meetings_booked':0,'qualified_meetings':0,'overdue':0,'untouched':0}
    summaries={}
    for row in rows:
        stat=summaries.setdefault(row['actor'],zero());m=row['method'];n=row['n']
        if m=='call':stat['calls']+=n
        elif m=='email':stat['emails']+=n
        elif m=='meeting' and row['outcome']=='meeting_held':stat['meetings']+=n
        if row['outcome']=='meeting_booked':stat['meetings_booked']+=n
    qualified=select(a.c.actor,func.count(func.distinct(a.c.account_id))).select_from(a.join(s.accounts,a.c.account_id==s.accounts.c.id)).where(
        event_scope(u),a.c.kind=='stage',a.c.outcome=='qualified_meeting',a.c.at>=cutoff(period))
    if actor:qualified=qualified.where(a.c.actor==actor)
    for who,n in c.execute(qualified.group_by(a.c.actor)):
        summaries.setdefault(who,zero())['qualified_meetings']=n
    filt=and_(account_scope(u),s.accounts.c.active.is_(True),s.accounts.c.approved.is_(True),s.accounts.c.assignee.is_not(None),not_blocked(s.accounts.c.id))
    if actor:filt=and_(filt,s.accounts.c.assignee==actor)
    due=select(s.tasks.c.assignee,func.count()).select_from(s.tasks.join(s.accounts,s.tasks.c.account_id==s.accounts.c.id)).where(
        filt,s.tasks.c.state=='open',s.tasks.c.due_at<=now(),s.tasks.c.assignee==s.accounts.c.assignee).group_by(s.tasks.c.assignee)
    for who,n in c.execute(due):summaries.setdefault(who,zero())['overdue']=n
    touched=exists(select(a.c.id).select_from(a.outerjoin(s.outreach,a.c.id==s.outreach.c.activity_id)).where(
        a.c.account_id==s.accounts.c.id,a.c.actor==s.accounts.c.assignee,a.c.kind=='contact',
        or_(s.outreach.c.method.in_(('call','email','meeting')),and_(s.outreach.c.method.is_(None),a.c.outcome!='note'))))
    for who,n in c.execute(select(s.accounts.c.assignee,func.count()).where(filt,~touched).group_by(s.accounts.c.assignee)):
        summaries.setdefault(who,zero())['untouched']=n
    labels={}
    if is_owner(u):
        # Include active reps who have not yet recorded any activity.
        for r in c.execute(select(s.members.c.subject,s.members.c.label,s.members.c.active).order_by(s.members.c.label).limit(500)).mappings():
            labels[r['subject']]=r['label']
            if r['active'] and (not actor or actor==r['subject']):summaries.setdefault(r['subject'],zero())
        labels[u['sub']]='Owner'
    else:
        labels[u['sub']]='You';summaries.setdefault(u['sub'],zero())
    total=zero()
    employees=[]
    for subject,stat in sorted(summaries.items(),key=lambda x:labels.get(x[0],x[0]).casefold()):
        for metric,value in stat.items():total[metric]+=value
        employees.append({'subject':subject,'name':labels.get(subject,'Former or other account'),**stat})
    return total,employees

def unread_count(c,u):
    if not is_owner(u):return None
    return c.execute(select(func.count()).select_from(s.activities).where(s.activities.c.kind=='contact',
        ~exists(select(s.reads.c.activity_id).where(s.reads.c.activity_id==s.activities.c.id,s.reads.c.reviewer==u['sub'])))).scalar_one()

def attach(app,store,access,admin,log):
    from .sales_api import Feedback,conflict
    @app.get('/v1/sales/activity')
    def list_activity(period:str=Query('7d',max_length=4),employee:str=Query('',max_length=200),
                      method:str=Query('',max_length=16),unread:bool=False,
                      offset:int=Query(0,ge=0,le=50000),limit:int=Query(30,ge=1,le=50),u=Depends(access)):
        if period not in PERIODS or (method and method not in METHODS):raise HTTPException(422,'Unknown activity filter')
        if not is_owner(u) and (employee or unread):raise HTTPException(403,'Owner filter required')
        with s.transaction(store,u) as c:
            q,read=base_events(u)
            q=q.where(s.activities.c.kind=='contact',s.activities.c.at>=cutoff(period))
            if employee:q=q.where(s.activities.c.actor==employee)
            if method:q=q.where(completion_method()==method)
            if unread:q=q.where(read.c.at.is_(None))
            rows=c.execute(q.order_by(s.activities.c.at.desc(),s.activities.c.id.desc()).offset(offset).limit(limit+1)).mappings().all()
            totals,employees=metrics(c,u,period,employee)
            return {'items':project_events(c,u,rows[:limit]),'next':offset+limit if len(rows)>limit else None,
                    'metrics':totals,'employees':employees if is_owner(u) else [],'unread':unread_count(c,u),
                    'period':period,'reported_only':True}
    def event(c,ident):
        row=c.execute(select(s.activities).where(s.activities.c.id==ident,s.activities.c.kind=='contact')).mappings().first()
        if not row:raise HTTPException(404,'Activity unavailable')
        return row
    def mark_read(c,u,ident):
        if not c.execute(select(s.reads.c.activity_id).where(s.reads.c.activity_id==ident,s.reads.c.reviewer==u['sub'])).first():
            c.execute(s.reads.insert().values(activity_id=ident,reviewer=u['sub'],at=now()))
            log(c,u,'activity_read',ident)
    @app.post('/v1/sales/activity/{ident}/read')
    def read_event(ident:str,u=Depends(admin)):
        with s.transaction(store,u,write=True) as c:
            event(c,ident);mark_read(c,u,ident)
            return {'state':'read'}
    @app.post('/v1/sales/activity/{ident}/feedback')
    def add_feedback(ident:str,body:Feedback,u=Depends(admin)):
        with s.transaction(store,u,write=True) as c:
            event(c,ident)
            fid=key('sales_feedback',[u['sub'],body.request_key])
            old=c.execute(select(s.feedback).where(s.feedback.c.id==fid)).mappings().first()
            if old:
                if old['activity_id']!=ident or old['note']!=body.note:conflict('Feedback request key conflict')
                return {'id':fid,'replayed':True}
            if c.execute(select(func.count()).select_from(s.feedback).where(s.feedback.c.activity_id==ident)).scalar_one()>=20:
                conflict('Feedback limit reached; keep further discussion in the account notes')
            c.execute(s.feedback.insert().values(id=fid,activity_id=ident,author=u['sub'],note=body.note,at=now()))
            mark_read(c,u,ident);log(c,u,'activity_feedback',ident)
            return {'id':fid,'replayed':False}
