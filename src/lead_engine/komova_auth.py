"""Shared Komova account verification without sharing password hashes/JWT keys.

Fixed TLS upstream, owner allowlist, server-side short-lived token, live /auth/me
on every request. This is delegated login, not a cross-domain SSO cookie.
"""
import os,secrets,time,threading,json,hashlib
from dataclasses import dataclass
import httpx
from fastapi import HTTPException,Request
from fastapi.responses import JSONResponse

UPSTREAM='https://internal.komodoworks.com'
ORIGIN='https://leads.komodoworks.com'
COOKIE='__Host-kw_komova'

@dataclass(frozen=True)
class Config:
    allowed_subjects:frozenset
    def __post_init__(self):
        if not self.allowed_subjects or len(self.allowed_subjects)>20 or any(not isinstance(s,str) or not 1<=len(s)<=200 for s in self.allowed_subjects):
            raise ValueError('Explicit Komova subject allowlist required')
    @classmethod
    def from_env(cls):
        if os.environ.get('KW_KOMOVA_AUTH_ENABLED')!='1':return None
        return cls(frozenset(s.strip() for s in os.environ.get('KW_KOMOVA_ALLOWED_SUBJECTS','').split(',') if s.strip()))

class Sessions:
    def __init__(self,config,client=None):
        self.config=config
        self.client=client or httpx.Client(timeout=8,follow_redirects=False,trust_env=False)
        self.sessions={};self.lock=threading.RLock();self.attempts=[]
    def profile(self,token):
        try:
            r=self.client.get(UPSTREAM+'/auth/me',headers={'Authorization':'Bearer '+token,'Accept':'application/json'})
            if r.status_code!=200 or len(r.content)>32000:raise ValueError()
            d=r.json();sub=d.get('id')
            if not isinstance(sub,str) or sub not in self.config.allowed_subjects or d.get('role')!='admin' or d.get('mustChangePassword') is not False:raise ValueError()
            return sub
        except Exception:raise HTTPException(401,'Komova account unavailable or not authorised') from None
    def prune(self):
        now=time.monotonic()
        self.sessions={k:v for k,v in self.sessions.items() if v['expires']>now}
        self.attempts=[t for t in self.attempts if now-t<60]
    def login(self,request,body):
        if request.headers.get('origin')!=ORIGIN:raise HTTPException(403,'Invalid login origin')
        if not isinstance(body,dict) or set(body)!={'email','password'}:raise HTTPException(400,'Invalid login request')
        email,password=body['email'],body['password']
        if not isinstance(email,str) or not isinstance(password,str) or not 3<=len(email)<=254 or not 1<=len(password)<=1024:raise HTTPException(400,'Invalid login request')
        with self.lock:
            self.prune()
            if len(self.attempts)>=10 or len(self.sessions)>=50:raise HTTPException(429,'Login capacity reached')
            self.attempts.append(time.monotonic())
        try:
            r=self.client.post(UPSTREAM+'/auth/login',json={'email':email,'password':password},headers={'Accept':'application/json'})
            if r.status_code!=200 or len(r.content)>32000:raise ValueError()
            d=r.json();token=d.get('token')
            if not isinstance(token,str) or not 20<=len(token)<=8192 or d.get('mustChangePassword') is not False:raise ValueError()
            sub=self.profile(token)
        except Exception:raise HTTPException(401,'Komova login failed') from None
        with self.lock:
            self.prune()
            if len(self.sessions)>=50:raise HTTPException(429,'Login capacity reached')
            self.sessions.pop(request.cookies.get(COOKIE,''),None)
            sid=secrets.token_urlsafe(32)
            self.sessions[sid]={'sub':'komova:'+sub,'token':token,'csrf':secrets.token_urlsafe(32),'expires':time.monotonic()+900}
        response=JSONResponse({'status':'signed_in'})
        response.set_cookie(COOKIE,sid,secure=True,httponly=True,samesite='strict',path='/',max_age=900)
        return response
    def user(self,request):
        sid=request.cookies.get(COOKIE,'')
        with self.lock:
            self.prune();s=self.sessions.get(sid)
        if not s:raise HTTPException(401,'Authentication required')
        if request.method not in ('GET','HEAD','OPTIONS'):
            if request.headers.get('origin')!=ORIGIN or not secrets.compare_digest(s['csrf'],request.headers.get('x-csrf-token','')):raise HTTPException(403,'CSRF check failed')
        try:sub=self.profile(s['token'])
        except HTTPException:
            with self.lock:self.sessions.pop(sid,None)
            raise
        if 'komova:'+sub!=s['sub']:raise HTTPException(401,'Session mismatch')
        with self.lock:
            if self.sessions.get(sid) is not s:raise HTTPException(401,'Session ended')
        return {'sub':s['sub'],'roles':['owner'],'csrf':s['csrf']}
    def issue_mcp_token(self,request):
        self.user(request)
        sid=request.cookies.get(COOKIE,'')
        token=secrets.token_urlsafe(32)
        with self.lock:
            self.prune()
            if sid not in self.sessions:raise HTTPException(401,'Session ended')
            # Only the hash is retained. The credential expires/revokes with
            # this authenticated Komova session; no upstream token is exposed.
            self.sessions[sid]['mcp_digest']=hashlib.sha256(token.encode()).hexdigest()
            lifetime=max(0,int(self.sessions[sid]['expires']-time.monotonic()))
        return {'token':token,'expires_in':lifetime,'scope':'owner_mcp'}
    def mcp_user(self,request):
        header=request.headers.get('authorization','')
        if not header:return self.user(request)
        if not header.startswith('Bearer ') or len(header)>120:raise HTTPException(401,'Invalid MCP credential')
        digest=hashlib.sha256(header[7:].encode()).hexdigest()
        with self.lock:
            self.prune()
            found=next(((sid,s) for sid,s in self.sessions.items() if s.get('mcp_digest') and secrets.compare_digest(s['mcp_digest'],digest)),None)
        if not found:raise HTTPException(401,'MCP credential unavailable')
        sid,s=found
        try:sub=self.profile(s['token'])
        except HTTPException:
            with self.lock:self.sessions.pop(sid,None)
            raise
        with self.lock:
            if self.sessions.get(sid) is not s or s.get('mcp_digest')!=digest or s['expires']<=time.monotonic() or s['sub']!='komova:'+sub:raise HTTPException(401,'MCP session ended')
        return {'sub':s['sub'],'roles':['owner']}
    def routes(self,app):
        if os.environ.get('KW_MCP_ENABLED')=='1':
            @app.post('/auth/mcp-token')
            def mint_mcp_token(request:Request):return self.issue_mcp_token(request)
        @app.post('/auth/komova/login')
        async def login(request:Request):
            if request.headers.get('origin')!=ORIGIN or request.headers.get('content-type','').split(';')[0]!='application/json':
                raise HTTPException(403,'Invalid login origin')
            raw=bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw)>4096:raise HTTPException(413,'Login request too large')
            try:body=json.loads(raw)
            except ValueError:raise HTTPException(400,'Invalid login request') from None
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(self.login,request,body)
        @app.get('/auth/session')
        def session(request:Request):
            u=self.user(request);return {'roles':u['roles'],'csrf':u['csrf']}
        @app.post('/auth/logout')
        def logout(request:Request):
            self.user(request)
            with self.lock:s=self.sessions.pop(request.cookies.get(COOKIE,''),None)
            if s:
                try:self.client.post(UPSTREAM+'/auth/logout',headers={'Authorization':'Bearer '+s['token']})
                except Exception:pass
            response=JSONResponse({'status':'logged_out'})
            response.delete_cookie(COOKIE,path='/',secure=True,httponly=True,samesite='strict')
            return response
