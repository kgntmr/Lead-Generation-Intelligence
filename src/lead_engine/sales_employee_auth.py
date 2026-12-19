"""Owner-issued employee identities; no upstream account or shared secrets.

The only local role is sales_rep, scoped by existing membership/assignment RLS.
Invitation tokens and passwords are never persisted in plaintext. Sessions are
short-lived, server-memory-only, and checked against both revocation epochs.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, text, update
from starlette.concurrency import run_in_threadpool

from . import sales_store as s
from .komova_auth import ORIGIN, COOKIE as OWNER_COOKIE
from .store import now

COOKIE='__Host-kw_employee'
PREFIX='employee:'
ITERATIONS=600_000
INVITE_HOURS=48
SESSION_SECONDS=8*3600
TOKEN=re.compile(r'[A-Za-z0-9_-]{43}')
EMAIL=re.compile(r'[a-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}')


def email_address(value):
    if not isinstance(value,str):raise HTTPException(422,'Enter a valid work email')
    value=value.strip().lower()
    if not 3<=len(value)<=254 or not EMAIL.fullmatch(value) or '..' in value or len(value.split('@')[0])>64:
        raise HTTPException(422,'Enter a valid work email')
    return value


def password_hash(password,salt=None):
    salt=salt or secrets.token_hex(16)
    try:encoded=password.encode('utf-8')
    except UnicodeError:raise HTTPException(422,'Invalid password characters') from None
    derived=hashlib.pbkdf2_hmac('sha256',encoded,bytes.fromhex(salt),ITERATIONS)
    return f'pbkdf2_sha256${ITERATIONS}${salt}${derived.hex()}'


def compare_password(password,encoded):
    # Unknown, inactive and invited identities perform the same KDF work.
    valid=False;salt='0'*32;expected='0'*64
    if encoded:
        parts=encoded.split('$')
        if len(parts)==4 and parts[0]=='pbkdf2_sha256' and parts[1]==str(ITERATIONS) and re.fullmatch('[a-f0-9]{32}',parts[2]) and re.fullmatch('[a-f0-9]{64}',parts[3]):
            salt,expected=parts[2:];valid=True
    actual=password_hash(password,salt).rsplit('$',1)[1]
    return hmac.compare_digest(actual,expected) and valid


def digest(value):return hashlib.sha256(value.encode('ascii')).hexdigest()


def token_value(value):
    return isinstance(value,str) and TOKEN.fullmatch(value) is not None


def invite():
    raw=secrets.token_urlsafe(32)
    expires=(datetime.now(timezone.utc)+timedelta(hours=INVITE_HOURS)).isoformat(timespec='seconds')
    return raw,expires


@contextmanager
def auth_transaction(store,*,email='',token='',subject='',write=False):
    with store.engine.begin() as c:
        if c.dialect.name=='postgresql':
            c.execute(text("""SELECT set_config('kw.sales_owner','0',true),set_config('kw.sales_subject',:sub,true),
              set_config('kw.sales_auth_subject',:sub,true),set_config('kw.sales_auth_email',:email,true),
              set_config('kw.sales_auth_invite',:invite,true)"""),{'sub':subject,'email':email,'invite':token})
            lock='pg_advisory_xact_lock' if write else 'pg_advisory_xact_lock_shared'
            c.execute(text(f'SELECT {lock}(726104025)'))
        elif write:c.exec_driver_sql('BEGIN IMMEDIATE')
        yield c


def choose_subject(c,subject):
    if c.dialect.name=='postgresql':
        c.execute(text("SELECT set_config('kw.sales_subject',:sub,true),set_config('kw.sales_auth_subject',:sub,true)"),{'sub':subject})
    return c.execute(select(s.members).where(s.members.c.subject==subject)).mappings().first()


def cookie_delete(response,name):
    response.delete_cookie(name,path='/',secure=True,httponly=True,samesite='strict')


class EmployeeSessions:
    def __init__(self,store,upstream):
        self.store=store;self.upstream=upstream;self.lock=threading.RLock();self.sessions={};self.attempts=[]

    def prune(self):
        at=time.monotonic()
        self.sessions={key:v for key,v in self.sessions.items() if v['expires']>at}
        self.attempts=[(key,t) for key,t in self.attempts if at-t<60]

    def limit(self,key):
        # Bounded global and per-identity budget, independent of source IP and
        # attacker-controlled forwarded headers. No raw email or token retained.
        with self.lock:
            self.prune()
            if len(self.attempts)>=24 or sum(k==key for k,t in self.attempts)>=5:
                raise HTTPException(429,'Too many attempts. Wait a minute and try again.')
            self.attempts.append((key,time.monotonic()))

    def clear(self,request,response):
        with self.lock:self.sessions.pop(request.cookies.get(COOKIE,''),None)
        cookie_delete(response,COOKIE)
        return response

    def login(self,request,body):
        if set(body)!={'email','password'}:raise HTTPException(400,'Invalid sign-in request')
        email=email_address(body['email']);password=body['password']
        if not isinstance(password,str) or not 1<=len(password)<=256:raise HTTPException(400,'Invalid sign-in request')
        self.limit(digest(email))
        with auth_transaction(self.store,email=email) as c:
            row=c.execute(select(s.credentials).where(s.credentials.c.email==email)).mappings().first()
            member=choose_subject(c,row['subject']) if row else None
            ok=compare_password(password,row['password_hash'] if row and member and member['active'] else None)
            if not ok or not row or not member or not row['subject'].startswith(PREFIX):raise HTTPException(401,'Employee sign-in failed')
            session={'sub':row['subject'],'generation':row['generation'],'member_version':member['version'],
                     'csrf':secrets.token_urlsafe(32),'expires':time.monotonic()+SESSION_SECONDS}
        with self.lock:
            self.prune()
            self.sessions.pop(request.cookies.get(COOKIE,''),None)
            if len(self.sessions)>=200:raise HTTPException(429,'Sign-in capacity reached')
            sid=secrets.token_urlsafe(32);self.sessions[sid]=session
        # Do not let two different authenticated identities share one browser.
        with self.upstream.lock:self.upstream.sessions.pop(request.cookies.get(OWNER_COOKIE,''),None)
        response=JSONResponse({'status':'signed_in'})
        cookie_delete(response,OWNER_COOKIE)
        response.set_cookie(COOKIE,sid,secure=True,httponly=True,samesite='strict',path='/',max_age=SESSION_SECONDS)
        return response

    def setup(self,request,body):
        if set(body)!={'invite','password'} or not token_value(body['invite']):raise HTTPException(400,'Invalid or expired invitation')
        password=body['password']
        if not isinstance(password,str) or not 15<=len(password)<=256 or not password.strip():raise HTTPException(422,'Use a password of 15 to 256 characters')
        hashed=digest(body['invite']);self.limit(hashed)
        # Expensive hashing before acquiring the exclusive database lock.
        encoded=password_hash(password)
        with auth_transaction(self.store,token=hashed,write=True) as c:
            row=c.execute(select(s.credentials).where(s.credentials.c.invite_digest==hashed)).mappings().first()
            if not row or not row['invite_expires'] or row['invite_expires']<=now() or not row['subject'].startswith(PREFIX):raise HTTPException(400,'Invalid or expired invitation')
            member=choose_subject(c,row['subject'])
            if not member or not member['active']:raise HTTPException(400,'Invalid or expired invitation')
            c.execute(update(s.credentials).where(s.credentials.c.subject==row['subject'],s.credentials.c.invite_digest==hashed).values(
                password_hash=encoded,invite_digest=None,invite_expires=None,generation=row['generation']+1,updated_at=now()))
        return {'status':'password_set','email':row['email']}

    def user(self,request):
        sid=request.cookies.get(COOKIE,'')
        with self.lock:self.prune();session=self.sessions.get(sid)
        if not session:raise HTTPException(401,'Authentication required')
        if request.method not in ('GET','HEAD','OPTIONS') and (request.headers.get('origin')!=ORIGIN or not secrets.compare_digest(session['csrf'],request.headers.get('x-csrf-token',''))):
            raise HTTPException(403,'CSRF check failed')
        with auth_transaction(self.store,subject=session['sub']) as c:
            row=c.execute(select(s.credentials.c.generation,s.credentials.c.password_hash).where(s.credentials.c.subject==session['sub'])).first()
            member=choose_subject(c,session['sub'])
            valid=row and row.password_hash and row.generation==session['generation'] and member and member['active'] and member['version']==session['member_version']
        with self.lock:
            if not valid or self.sessions.get(sid) is not session or session['expires']<=time.monotonic():
                self.sessions.pop(sid,None);raise HTTPException(401,'Employee session ended')
        return {'sub':session['sub'],'roles':['sales_rep'],'csrf':session['csrf'],
                'employee_generation':session['generation'],'employee_member_version':session['member_version']}

    def logout(self,request):
        # Even a revoked session can clear its cookie; require same origin and
        # CSRF for an existing valid server-side session.
        if request.headers.get('origin')!=ORIGIN:raise HTTPException(403,'Invalid sign-out origin')
        with self.lock:
            self.prune();session=self.sessions.get(request.cookies.get(COOKIE,''))
            if session and not secrets.compare_digest(session['csrf'],request.headers.get('x-csrf-token','')):raise HTTPException(403,'CSRF check failed')
        return self.clear(request,JSONResponse({'status':'logged_out'}))

    def routes(self,app):
        async def receive(request):
            if request.headers.get('origin')!=ORIGIN or request.headers.get('content-type','').split(';')[0]!='application/json':raise HTTPException(403,'Invalid authentication origin')
            raw=bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw)>4096:raise HTTPException(413,'Authentication request too large')
            try:body=json.loads(raw)
            except (ValueError,UnicodeError):raise HTTPException(400,'Invalid authentication request') from None
            if not isinstance(body,dict):raise HTTPException(400,'Invalid authentication request')
            return body
        @app.post('/auth/employee/login')
        async def login(request:Request):return await run_in_threadpool(self.login,request,await receive(request))
        @app.post('/auth/employee/setup')
        async def setup(request:Request):return await run_in_threadpool(self.setup,request,await receive(request))


def create_employee(c,u,name,email,log):
    if c.execute(select(s.credentials.c.subject).where(s.credentials.c.email==email)).first():raise HTTPException(409,'An employee account with this email already exists')
    subject=PREFIX+uuid4().hex;raw,expires=invite()
    c.execute(s.members.insert().values(subject=subject,label=name,active=True,version=1,updated_at=now()))
    c.execute(s.credentials.insert().values(subject=subject,email=email,password_hash=None,invite_digest=digest(raw),invite_expires=expires,generation=1,updated_at=now()))
    log(c,u,'employee_invited',subject)
    return {'subject':subject,'email':email,'invite':raw,'expires_at':expires}


def reset_employee(c,u,subject,version,log):
    member=c.execute(select(s.members).where(s.members.c.subject==subject)).mappings().first()
    row=c.execute(select(s.credentials).where(s.credentials.c.subject==subject)).mappings().first()
    if not row or not member:raise HTTPException(404,'Employee account unavailable')
    if not member['active']:raise HTTPException(409,'Re-enable the employee before issuing an invitation')
    if member['version']!=version:raise HTTPException(409,'Employee changed; refresh and try again')
    raw,expires=invite()
    c.execute(update(s.credentials).where(s.credentials.c.subject==subject).values(password_hash=None,invite_digest=digest(raw),invite_expires=expires,generation=row['generation']+1,updated_at=now()))
    c.execute(update(s.members).where(s.members.c.subject==subject).values(version=version+1,updated_at=now()))
    log(c,u,'employee_invitation_reset',subject)
    return {'subject':subject,'email':row['email'],'invite':raw,'expires_at':expires}
