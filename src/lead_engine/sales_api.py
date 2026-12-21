"""Authenticated account-first sales workspace.

All access is scoped on the server. No endpoint sends outreach, runs research,
imports files, or exposes predicted/private research contacts to employees.
"""
from datetime import date, datetime, timedelta, timezone
import json
from typing import Literal
from uuid import uuid4

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update, func, or_, and_
from . import sales_store as s
from . import sales_activity as activity_feed
from . import sales_employee_auth as employee
from .store import key, digest, now

STAGES=('new','attempted','conversation','meeting_booked','qualified_meeting','proposal','won','lost')
METHOD_OUTCOMES={
    'call':('not_reached','connected','callback','wrong_number','wrong_person','not_interested','do_not_contact','meeting_booked'),
    'email':('email_sent','email_replied','email_bounced','wrong_person','not_interested','do_not_contact','callback','meeting_booked'),
    'meeting':('meeting_held','meeting_no_show','callback','not_interested','do_not_contact','meeting_booked'),
    'other':('task_completed',),
    'note':('note',),
}
OUTCOMES=tuple(dict.fromkeys(o for choices in METHOD_OUTCOMES.values() for o in choices))
def genuine_note(value):
    clean=value.strip()
    if len(clean)<3 or not any(ch.isalnum() for ch in clean) or clean.casefold().rstrip('.!') in {'done','n/a','none','called','sent','test','nil','na'}:
        raise ValueError('Enter a brief, meaningful note about the outcome')
    return clean
ORDER={'mobile':0,'email':1,'office':2}

class Body(BaseModel):
    model_config=ConfigDict(extra='forbid')
class Member(Body):
    subject:str=Field(min_length=1,max_length=200)
    label:str=Field(min_length=1,max_length=120)
    active:bool
    expected_version:int=Field(ge=0)
class EmployeeCreate(Body):
    name:str=Field(min_length=1,max_length=120)
    email:str=Field(min_length=3,max_length=254)
class EmployeeReset(Body):
    expected_version:int=Field(ge=1)
class Review(Body):
    approved:bool
    expected_version:int=Field(ge=1)
    contact_ids:list[str]=Field(default_factory=list,max_length=100)
    confirmed_fit_and_business_use:bool=False
    reason:str=Field(min_length=1,max_length=500)
class Assignment(Body):
    subject:str|None=Field(default=None,max_length=200)
    priority:int=Field(default=2,ge=1,le=3)
    expected_version:int=Field(ge=1)
class Activity(Body):
    request_key:str=Field(min_length=8,max_length=80)
    expected_version:int=Field(ge=1)
    method:Literal['call','email','meeting','other','note']
    outcome:Literal['not_reached','connected','callback','wrong_number','wrong_person','not_interested','do_not_contact','meeting_booked','email_sent','email_replied','email_bounced','meeting_held','meeting_no_show','task_completed','note']
    contact_id:str|None=Field(default=None,max_length=80)
    note:str=Field(min_length=3,max_length=1500)
    due_at:str|None=Field(default=None,max_length=40)
    @field_validator('note')
    @classmethod
    def note_required(cls,value):return genuine_note(value)
class Stage(Body):
    stage:Literal['new','attempted','conversation','meeting_booked','qualified_meeting','proposal','won','lost']
    expected_version:int=Field(ge=1)
    reason:str=Field(min_length=1,max_length=500)
class TaskComplete(Activity):
    expected_task_version:int=Field(ge=1)
class Feedback(Body):
    request_key:str=Field(min_length=8,max_length=80)
    note:str=Field(min_length=3,max_length=1500)
    @field_validator('note')
    @classmethod
    def note_required(cls,value):return genuine_note(value)
class CorrectionReview(Body):
    decision:Literal['block_contact','keep_for_research','dismiss']
    reason:str=Field(min_length=1,max_length=500)
class Correction(Body):
    request_key:str=Field(min_length=8,max_length=80)
    expected_version:int=Field(ge=1)
    contact_id:str=Field(min_length=1,max_length=80)
    note:str=Field(min_length=1,max_length=1000)

def owner(u):return 'owner' in u['roles']
def conflict(msg='Record changed; refresh and try again'):raise HTTPException(409,msg)
def log(c,u,action,target,reason=''):
    c.execute(s.audit.insert().values(id=uuid4().hex,actor=u['sub'],action=action,target=target,at=now(),reason=reason))
def block(c,ident,kind):
    if not c.execute(select(s.blocks.c.id).where(s.blocks.c.id==ident)).first():
        c.execute(s.blocks.insert().values(id=ident,kind=kind,at=now()))
def scope(u):
    return s.accounts.c.active.is_(True) if owner(u) else and_(s.accounts.c.active.is_(True),s.accounts.c.approved.is_(True),s.accounts.c.assignee==u['sub'])
def not_blocked(col):
    return ~col.in_(select(s.blocks.c.id))
def get_account(c,u,ident,*,version=None,allow_blocked=False):
    row=c.execute(select(s.accounts).where(s.accounts.c.id==ident,scope(u))).mappings().first()
    if not row or (not allow_blocked and c.execute(select(s.blocks.c.id).where(s.blocks.c.id==ident)).first()):
        raise HTTPException(404,'Account unavailable')
    if version is not None and row['version']!=version:conflict()
    return row
def contact_select(ident,*,approved=True):
    q=select(s.contacts).where(s.contacts.c.account_id==ident,s.contacts.c.active.is_(True),
        s.contacts.c.expires_on>=s.today(),
        s.contacts.c.source_version.in_(select(s.imports.c.version).where(s.imports.c.reconciled_at >= (date.today()-timedelta(days=7)).isoformat())),not_blocked(s.contacts.c.id),not_blocked(s.contacts.c.person_id),not_blocked(s.contacts.c.account_id))
    return q.where(s.contacts.c.approved.is_(True)) if approved else q
def contact_rows(c,ident,*,approved=True):
    return sorted(c.execute(contact_select(ident,approved=approved)).mappings(),key=lambda x:(ORDER[x['channel']],x['title'].casefold(),x['name']))
def safe_profile(row):
    return json.loads(row['profile_json'])
def summary(row, count, blocked=False):
    p=safe_profile(row)
    cls=p.get('classification',{})
    return {'id':row['id'],'label':row['label'],'sector':cls.get('subindustry') or ', '.join(cls.get('industries',[])),
            'approved':row['approved'],'assignee':row['assignee'],'priority':row['priority'],'stage':row['stage'],
            'version':row['version'],'source_version':row['source_version'],'contact_count':count,'blocked':blocked}
def channel(row):
    return {k:row[k] for k in ('id','name','title','channel','value','approved','expires_on')}|{'evidence':json.loads(row['evidence_json'])}
def changed(c,row,**fields):
    result=c.execute(update(s.accounts).where(s.accounts.c.id==row['id'],s.accounts.c.version==row['version']).values(version=row['version']+1,updated_at=now(),**fields))
    if result.rowcount!=1:conflict()
    return row['version']+1
def activity_scope(u):
    return True if owner(u) else s.activities.c.actor==u['sub']
def task_scope(u):
    return True if owner(u) else s.tasks.c.assignee==u['sub']

def attach(app,store,user,*,sales_only=False,employee_accounts=False):
    @app.get('/v1/sales/session')
    def session(u=Depends(user)):
        roles=set(u['roles'])
        role='owner' if 'owner' in roles else 'sales_rep' if 'sales_rep' in roles else 'research'
        if sales_only and role=='research':raise HTTPException(403,'Sales access must be granted by the workspace owner')
        return {'role':role,'enabled':store is not None,'subject':u['sub']}
    def access(u=Depends(user)):
        if not (owner(u) or 'sales_rep' in u['roles']):raise HTTPException(403,'Sales workspace access required')
        if store is None:raise HTTPException(503,'Sales workspace not enabled')
        return u
    def admin(u=Depends(access)):
        if not owner(u):raise HTTPException(403,'Owner access required')
        return u
    activity_feed.attach(app,store,access,admin,log)
    from . import sales_graph
    sales_graph.attach(app,store,admin,log)
    from . import sales_studio
    sales_studio.attach(app,store,admin)
    @app.get('/v1/sales/overview')
    def overview(u=Depends(access)):
        with s.transaction(store,u) as c:
            filt=scope(u) & not_blocked(s.accounts.c.id)
            counts=dict(c.execute(select(s.accounts.c.stage,func.count()).where(filt).group_by(s.accounts.c.stage)).all())
            eligible=select(s.accounts.c.id).where(filt)
            total=sum(counts.values())
            assigned=c.execute(select(func.count()).select_from(s.accounts).where(filt,s.accounts.c.assignee.is_not(None))).scalar_one()
            pending=c.execute(select(func.count()).select_from(s.accounts).where(filt,s.accounts.c.approved.is_(False))).scalar_one()
            task_count=c.execute(select(func.count()).select_from(s.tasks).where(s.tasks.c.account_id.in_(eligible),task_scope(u),s.tasks.c.state=='open',s.tasks.c.due_at<=now())).scalar_one()
            # Outcomes are actual activity counts, not forecasts or raw KLI inventory.
            outcome_counts=dict(c.execute(select(s.activities.c.outcome,func.count()).where(activity_scope(u),s.activities.c.kind=='contact',s.activities.c.account_id.in_(eligible)).group_by(s.activities.c.outcome)).all())
            result={'accounts':total,'assigned':assigned,'pending_review':pending,'due_tasks':task_count,'stages':counts,'outcomes':outcome_counts}
            if owner(u):
                version=c.execute(select(s.imports).order_by(s.imports.c.version.desc()).limit(1)).mappings().first()
                result['import']=({k:version[k] for k in ('version','imported_at','reconciled_at')}|{'counts':json.loads(version['counts_json'])}) if version else None
                result['unread_activity']=activity_feed.unread_count(c,u)
            return result
    @app.get('/v1/sales/accounts')
    def browse(q:str=Query('',max_length=120),stage:str=Query('',max_length=32),
               review:Literal['all','pending','approved']='all',limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0,le=50000),u=Depends(access)):
        with s.transaction(store,u) as c:
            filt=scope(u)
            if not owner(u):filt=filt & not_blocked(s.accounts.c.id)
            if q.strip():filt=filt & s.accounts.c.label.ilike('%'+q.strip().replace('%','\\%').replace('_','\\_')+'%',escape='\\')
            if stage:
                if stage not in STAGES:raise HTTPException(422,'Unknown stage')
                filt=filt & (s.accounts.c.stage==stage)
            if review!='all':filt=filt & s.accounts.c.approved.is_(review=='approved')
            rows=c.execute(select(s.accounts).where(filt).order_by(s.accounts.c.priority,s.accounts.c.label,s.accounts.c.id).offset(offset).limit(limit+1)).mappings().all()
            items=[summary(r,len(contact_rows(c,r['id'],approved=not owner(u))),bool(c.execute(select(s.blocks.c.id).where(s.blocks.c.id==r['id'])).first())) for r in rows[:limit]]
            return {'items':items,'next':offset+limit if len(rows)>limit else None}
    @app.get('/v1/sales/accounts/{ident}')
    def detail(ident:str,u=Depends(access)):
        with s.transaction(store,u) as c:
            row=get_account(c,u,ident,allow_blocked=owner(u))
            blocked=bool(c.execute(select(s.blocks.c.id).where(s.blocks.c.id==ident)).first())
            people=contact_rows(c,ident,approved=not owner(u)) if not blocked else []
            history=activity_feed.history(c,u,ident)
            due=c.execute(select(s.tasks).where(s.tasks.c.account_id==ident,task_scope(u),s.tasks.c.state=='open').order_by(s.tasks.c.due_at).limit(100)).mappings()
            return {**summary(row,len(people),blocked),'profile':safe_profile(row),'contacts':[channel(r) for r in people],
                'activity':history,
                'tasks':[dict(r) for r in due]}
    @app.get('/v1/sales/corrections')
    def pending_corrections(u=Depends(admin)):
        with s.transaction(store,u) as c:
            rows=c.execute(select(s.activities,s.accounts.c.label.label('company')).join(s.accounts,s.accounts.c.id==s.activities.c.account_id)
                .where(s.activities.c.kind=='correction',~s.activities.c.id.in_(select(s.corrections.c.id))).order_by(s.activities.c.at,s.activities.c.id).limit(100)).mappings()
            return {'items':[{k:r[k] for k in ('id','account_id','company','actor','contact_id','note','at')} for r in rows]}
    @app.post('/v1/sales/corrections/{ident}/review')
    def review_correction(ident:str,body:CorrectionReview,u=Depends(admin)):
        with s.transaction(store,u,write=True) as c:
            row=c.execute(select(s.activities).where(s.activities.c.id==ident,s.activities.c.kind=='correction')).mappings().first()
            if not row:raise HTTPException(404,'Correction unavailable')
            if c.execute(select(s.corrections.c.id).where(s.corrections.c.id==ident)).first():conflict('Correction already reviewed')
            if not body.reason.strip():raise HTTPException(422,'Reason required')
            if body.decision=='block_contact':block(c,row['contact_id'],'contact_correction')
            c.execute(s.corrections.insert().values(id=ident,reviewer=u['sub'],decision=body.decision,reason=body.reason,at=now()))
            log(c,u,'correction_reviewed',ident,body.reason)
            return {'state':'reviewed'}
    @app.get('/v1/sales/export')
    def export(u=Depends(admin)):
        import csv,io
        from fastapi.responses import Response
        def safe(x):
            v=str(x or '')
            return "'"+v if v.lstrip().startswith(('=','+','-','@')) or any(ch in v for ch in ('\t','\r','\n')) else v
        with s.transaction(store,u,write=True) as c:
            selected=c.execute(select(s.accounts).where(s.accounts.c.active.is_(True),s.accounts.c.approved.is_(True),not_blocked(s.accounts.c.id)).order_by(s.accounts.c.label).limit(1001)).mappings().all()
            if len(selected)>1000:conflict('Export limit exceeded; use a narrower authorised export')
            out=io.StringIO();w=csv.writer(out)
            w.writerow(['Company','Name','Role','Channel','Published value','Source','Role source','Review due','Status'])
            rows=0
            for account in selected:
                for r in contact_rows(c,account['id']):
                    evidence=json.loads(r['evidence_json'])
                    w.writerow([safe(x) for x in (account['label'],r['name'],r['title'],r['channel'],r['value'],evidence['contact']['source'],evidence['role']['source'],r['expires_on'],'Published, reachability unverified')]);rows+=1
                    if rows>10000:conflict('Export limit exceeded')
            log(c,u,'approved_export','sales_projection',str(rows)+' rows')
            return Response(out.getvalue(),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="komodoworks-approved-contacts.csv"'})
    @app.get('/v1/sales/people')
    def people(offset:int=Query(0,ge=0,le=50000),u=Depends(admin)):
        with s.transaction(store,u) as c:
            rows=c.execute(select(s.contacts,s.accounts.c.label.label('company')).join(s.accounts,s.accounts.c.id==s.contacts.c.account_id)
                .where(s.accounts.c.active.is_(True),s.contacts.c.active.is_(True),s.contacts.c.expires_on>=s.today(),s.contacts.c.source_version.in_(select(s.imports.c.version).where(s.imports.c.reconciled_at >= (date.today()-timedelta(days=7)).isoformat())),
                       not_blocked(s.contacts.c.id),not_blocked(s.contacts.c.person_id),not_blocked(s.contacts.c.account_id))
                .order_by(s.contacts.c.name,s.contacts.c.id).offset(offset).limit(51)).mappings().all()
            return {'items':[{k:r[k] for k in ('id','account_id','company','name','title','channel','approved')} for r in rows[:50]],
                    'next':offset+50 if len(rows)>50 else None}
    @app.get('/v1/sales/team')
    def team(u=Depends(admin)):
        with s.transaction(store,u) as c:
            rows=c.execute(select(s.members).order_by(s.members.c.label).limit(500)).mappings().all()
            local={r['subject']:dict(r) for r in c.execute(select(s.credentials.c.subject,s.credentials.c.email,
                s.credentials.c.password_hash.is_not(None).label('password_set'),s.credentials.c.invite_expires)).mappings()} if employee_accounts else {}
            return {'items':[dict(r)|({'email':local[r['subject']]['email'],'local_account':True,
                'password_set':local[r['subject']]['password_set'],'invite_expires':local[r['subject']]['invite_expires']} if r['subject'] in local else {}) for r in rows],
                'employee_accounts':employee_accounts}
    if employee_accounts:
        @app.post('/v1/sales/team/employees')
        def create_employee(body:EmployeeCreate,u=Depends(admin)):
            name=body.name.strip();email=employee.email_address(body.email)
            if not name or not any(ch.isalpha() for ch in name):raise HTTPException(422,'Enter an employee name')
            with s.transaction(store,u,write=True) as c:return employee.create_employee(c,u,name,email,log)
        @app.post('/v1/sales/team/employees/{subject}/reset')
        def reset_employee(subject:str,body:EmployeeReset,u=Depends(admin)):
            with s.transaction(store,u,write=True) as c:return employee.reset_employee(c,u,subject,body.expected_version,log)
    @app.post('/v1/sales/team')
    def member(body:Member,u=Depends(admin)):
        if body.subject==u['sub'] or not body.subject.strip() or body.subject!=body.subject.strip() or not body.label.strip():
            raise HTTPException(422,'Use a distinct existing identity subject and label')
        with s.transaction(store,u,write=True) as c:
            old=c.execute(select(s.members).where(s.members.c.subject==body.subject)).mappings().first()
            if old:
                if old['version']!=body.expected_version:conflict()
                c.execute(update(s.members).where(s.members.c.subject==body.subject).values(label=body.label.strip(),active=body.active,version=old['version']+1,updated_at=now()))
            else:
                if body.subject.startswith(employee.PREFIX):raise HTTPException(422,'Use Create employee for a local account')
                if body.expected_version!=0:conflict()
                c.execute(s.members.insert().values(subject=body.subject,label=body.label.strip(),active=body.active,version=1,updated_at=now()))
            if employee_accounts and not body.active and body.subject.startswith(employee.PREFIX):
                c.execute(update(s.credentials).where(s.credentials.c.subject==body.subject).values(invite_digest=None,invite_expires=None,updated_at=now()))
            log(c,u,'member_enabled' if body.active else 'member_revoked',body.subject)
            return {'status':'saved'}
    @app.post('/v1/sales/accounts/{ident}/review')
    def review_account(ident:str,body:Review,u=Depends(admin)):
        with s.transaction(store,u,write=True) as c:
            row=get_account(c,u,ident,version=body.expected_version)
            eligible={r['id'] for r in contact_rows(c,ident,approved=False)}
            wanted=set(body.contact_ids)
            if body.approved and (not body.confirmed_fit_and_business_use or not wanted or not wanted<=eligible or not body.reason.strip()):
                conflict('Confirm company fit and permitted business use; choose at least one current evidence-supported channel')
            c.execute(update(s.contacts).where(s.contacts.c.account_id==ident).values(approved=False))
            if body.approved:
                c.execute(update(s.contacts).where(s.contacts.c.account_id==ident,s.contacts.c.id.in_(wanted)).values(approved=True))
            version=changed(c,row,approved=body.approved)
            log(c,u,'account_approved' if body.approved else 'approval_withdrawn',ident,body.reason)
            return {'version':version}
    @app.post('/v1/sales/accounts/{ident}/assign')
    def assign(ident:str,body:Assignment,u=Depends(admin)):
        with s.transaction(store,u,write=True) as c:
            row=get_account(c,u,ident,version=body.expected_version,allow_blocked=body.subject is None)
            if body.subject is not None:
                if not row['approved'] or not contact_rows(c,ident):conflict('Approve current contact evidence before assigning')
                if not c.execute(select(s.members.c.subject).where(s.members.c.subject==body.subject,s.members.c.active.is_(True))).first():
                    conflict('Active employee required')
            if row['assignee']!=body.subject:
                c.execute(update(s.tasks).where(s.tasks.c.account_id==ident,s.tasks.c.state=='open').values(state='cancelled',version=s.tasks.c.version+1))
            version=changed(c,row,assignee=body.subject,priority=body.priority)
            log(c,u,'assignment_changed',ident)
            return {'version':version}
    @app.get('/v1/sales/tasks')
    def task_list(limit:int=Query(100,ge=1,le=100),u=Depends(access)):
        with s.transaction(store,u) as c:
            rows=c.execute(select(s.tasks,s.accounts.c.label.label('company')).join(s.accounts,s.accounts.c.id==s.tasks.c.account_id)
                .where(scope(u),not_blocked(s.accounts.c.id),task_scope(u),s.tasks.c.state=='open').order_by(s.tasks.c.due_at,s.tasks.c.id).limit(limit)).mappings()
            return {'items':[dict(r) for r in rows]}
    @app.post('/v1/sales/tasks/{ident}/complete')
    def complete_task(ident:str,body:TaskComplete,u=Depends(access)):
        with s.transaction(store,u,write=True) as c:
            task=c.execute(select(s.tasks).where(s.tasks.c.id==ident,task_scope(u))).mappings().first()
            if not task:raise HTTPException(404,'Task unavailable')
            return commit_activity(c,u,task['account_id'],body,task=task)
    def insert_event(c,u,row,ident,kind,outcome,contact,note,hash_):
        c.execute(s.activities.insert().values(id=ident,account_id=row['id'],actor=u['sub'],kind=kind,outcome=outcome,contact_id=contact,note=note,at=now(),payload_hash=hash_))
        log(c,u,kind,row['id'])
    def replay(c,u,account_id,request_key,body,kind,task_id=None):
        ident=key('sales_event',[u['sub'],request_key]);payload=digest([account_id,kind,body.model_dump()]+([task_id] if task_id else []))
        old=c.execute(select(s.activities).where(s.activities.c.id==ident,activity_scope(u))).mappings().first()
        if old:
            if old['payload_hash']!=payload or old['account_id']!=account_id:conflict('Request key conflict')
            return ident,payload,True
        return ident,payload,False
    def commit_activity(c,u,ident,body,*,task=None):
        row=get_account(c,u,ident,allow_blocked=True)
        event_id,payload,exists=replay(c,u,ident,body.request_key,body,'contact',task['id'] if task else None)
        if exists:return {'id':event_id,'replayed':True}
        row=get_account(c,u,ident,version=body.expected_version)
        if not row['approved']:conflict('Account approval required')
        if body.outcome not in METHOD_OUTCOMES[body.method]:conflict('Choose an outcome for the selected activity type')
        if (body.method=='other' and task is None) or (body.method=='note' and task is not None):
            conflict('Choose a completed outreach or task activity type')
        if task is not None:
            if task['version']!=body.expected_task_version or task['state']!='open':conflict('Follow-up already changed')
            if task['assignee']!=row['assignee']:conflict('Follow-up assignment changed')
        contacts_by_id={r['id']:r for r in contact_rows(c,ident)}
        if body.method in ('call','email') and body.contact_id not in contacts_by_id:
            conflict('Choose an approved current business contact')
        if body.contact_id and body.contact_id not in contacts_by_id:conflict('Contact no longer eligible')
        if body.method in ('call','email'):
            actual=contacts_by_id[body.contact_id]['channel']
            if (body.method=='email')!=(actual=='email'):conflict('Contact channel does not match the selected activity')
        if body.outcome in ('callback','meeting_booked') and not body.due_at:conflict('Follow-up or meeting due date required')
        if body.due_at and body.outcome in ('do_not_contact','not_interested','email_bounced','wrong_number','wrong_person'):
            conflict('Do not schedule follow-up for a suppressed or declined contact')
        due=None
        if body.due_at:
            try:due=s.timestamp(body.due_at)
            except (TypeError,ValueError):raise HTTPException(422,'Invalid follow-up date') from None
            if not row['assignee']:conflict('Assign an employee before scheduling')
        # Completing an existing task is an atomic part of the same event, not
        # an unaudited state toggle. Complete it before cancelling other tasks.
        if task is not None:
            result=c.execute(update(s.tasks).where(s.tasks.c.id==task['id'],s.tasks.c.version==task['version'],s.tasks.c.state=='open')
                .values(state='done',version=task['version']+1))
            if result.rowcount!=1:conflict('Follow-up already changed')
        if body.outcome in ('wrong_number','wrong_person','email_bounced'):
            channel_row=contacts_by_id[body.contact_id]
            block(c,channel_row['person_id'] if body.outcome=='wrong_person' else channel_row['id'],body.outcome)
        if body.outcome=='do_not_contact':
            block(c,ident,'do_not_contact')
            c.execute(update(s.tasks).where(s.tasks.c.account_id==ident,s.tasks.c.state=='open').values(state='cancelled',version=s.tasks.c.version+1))
        insert_event(c,u,row,event_id,'contact',body.outcome,body.contact_id,body.note,payload)
        c.execute(s.outreach.insert().values(activity_id=event_id,method=body.method,task_id=task['id'] if task else None))
        if task is not None:log(c,u,'task_completed',task['id'])
        if due:
            c.execute(s.tasks.insert().values(id=key('sales_task',event_id),account_id=ident,assignee=row['assignee'],due_at=due,
                label='Meeting' if body.outcome=='meeting_booked' else 'Follow up',state='open',version=1,created_at=now()))
        stage=row['stage']
        candidate={'not_reached':'attempted','email_sent':'attempted','email_bounced':'attempted','connected':'conversation','email_replied':'conversation','callback':'conversation','meeting_booked':'meeting_booked','meeting_held':'meeting_booked','not_interested':'lost','do_not_contact':'lost'}.get(body.outcome)
        if candidate and stage not in ('won','lost') and STAGES.index(candidate)>STAGES.index(stage):stage=candidate
        version=changed(c,row,stage=stage)
        return {'id':event_id,'version':version,'state':'done' if body.method!='note' else 'recorded','replayed':False}
    @app.post('/v1/sales/accounts/{ident}/activity')
    def activity(ident:str,body:Activity,u=Depends(access)):
        with s.transaction(store,u,write=True) as c:return commit_activity(c,u,ident,body)
    @app.post('/v1/sales/accounts/{ident}/stage')
    def stage(ident:str,body:Stage,u=Depends(access)):
        with s.transaction(store,u,write=True) as c:
            row=get_account(c,u,ident,version=body.expected_version)
            if not row['approved']:conflict('Account approval required')
            # Sales reps record qualified meetings and proposal progression; only
            # the owner may set revenue conversion outcomes or reopen a terminal stage.
            if not owner(u) and (body.stage in ('won','lost') or row['stage'] in ('won','lost')):
                raise HTTPException(403,'Owner review required for terminal outcome')
            if not body.reason.strip():raise HTTPException(422,'Reason required')
            insert_event(c,u,row,uuid4().hex,'stage',body.stage,None,body.reason,digest(body.model_dump()))
            return {'version':changed(c,row,stage=body.stage)}
    @app.post('/v1/sales/accounts/{ident}/corrections')
    def correction(ident:str,body:Correction,u=Depends(access)):
        with s.transaction(store,u,write=True) as c:
            row=get_account(c,u,ident)
            event_id,payload,exists=replay(c,u,ident,body.request_key,body,'correction')
            if exists:return {'id':event_id,'replayed':True}
            get_account(c,u,ident,version=body.expected_version)
            if body.contact_id not in {r['id'] for r in contact_rows(c,ident)}:conflict('Contact no longer eligible')
            # Correction stays an auditable suggestion, never a new evidence claim.
            insert_event(c,u,row,event_id,'correction','review_requested',body.contact_id,body.note,payload)
            return {'id':event_id,'version':changed(c,row)}
