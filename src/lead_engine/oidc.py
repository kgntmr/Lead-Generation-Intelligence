"""Single-instance OIDC BFF with server-side sessions and fixed Keycloak realm."""
import base64, hashlib, os, secrets, time, threading, logging
from urllib.parse import urlsplit, urlencode
from dataclasses import dataclass
import httpx, jwt
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse, JSONResponse

ROLES={'owner','researcher','reviewer','sales','auditor'}

@dataclass(frozen=True)
class Config:
    issuer:str
    client_id:str
    secret:str
    redirect_uri:str
    allow_loopback:bool=False

    def __post_init__(self):
        for url in (self.issuer,self.redirect_uri):
            p=urlsplit(url)
            if not p.hostname or p.username or p.password or p.query or p.fragment:
                raise ValueError('Invalid OIDC endpoint')
            if p.scheme!='https' and not (self.allow_loopback and p.scheme=='http' and p.hostname in ('localhost','127.0.0.1')):
                raise ValueError('HTTPS required')
        if self.issuer.endswith('/') or not self.redirect_uri.endswith('/auth/callback') or not self.client_id or not self.secret:
            raise ValueError('Invalid OIDC configuration')

    @classmethod
    def from_env(cls):
        if not os.environ.get('KW_OIDC_CLIENT_ID'):
            return None
        return cls(os.environ['KW_OIDC_ISSUER'],os.environ['KW_OIDC_CLIENT_ID'],os.environ['KW_OIDC_CLIENT_SECRET'],os.environ['KW_OIDC_REDIRECT_URI'])

class Sessions:
    def __init__(self,config,client=None):
        self.config=config
        self.client=client or httpx.Client(timeout=10,follow_redirects=False,trust_env=False)
        self.pending={};self.sessions={};self.lock=threading.RLock()
        self.jwks={};self.jwks_at=0

    def prune(self):
        now=time.time()
        self.pending={k:v for k,v in self.pending.items() if v['expires']>now}
        self.sessions={k:v for k,v in self.sessions.items() if v['expires']>now}

    def endpoint(self,suffix):
        return self.config.issuer+'/protocol/openid-connect/'+suffix

    def decode(self,token,audience,kind):
        if not isinstance(token,str) or len(token)>16384:raise ValueError('Invalid token')
        header=jwt.get_unverified_header(token);kid=header.get('kid')
        if header.get('alg')!='RS256' or not isinstance(kid,str) or len(kid)>200:raise ValueError('Invalid signing key')
        with self.lock:
            age=time.monotonic()-self.jwks_at
            if not self.jwks or age>300 or (kid not in self.jwks and age>5):
                res=self.client.get(self.endpoint('certs'));res.raise_for_status()
                if len(res.content)>256000:raise ValueError('Oversize key set')
                keys=res.json()['keys']
                self.jwks={k['kid']:jwt.PyJWK.from_dict(k).key for k in keys[:32] if k.get('kty')=='RSA' and k.get('use')=='sig' and k.get('alg','RS256')=='RS256'}
                self.jwks_at=time.monotonic()
            key=self.jwks.get(kid)
        if key is None:raise ValueError('Unknown key')
        data=jwt.decode(token,key,algorithms=['RS256'],issuer=self.config.issuer,audience=audience,options={'require':['exp','iat','sub','iss','aud']})
        if kind=='access' and (data.get('typ')!='Bearer' or data.get('azp')!=self.config.client_id):
            raise ValueError('Not a client access token')
        if kind=='id' and data.get('typ')=='Bearer':raise ValueError('Not an ID token')
        if not isinstance(data['sub'],str) or not 1<=len(data['sub'])<=200:raise ValueError('Invalid subject')
        return data

    def login(self):
        with self.lock:
            self.prune()
            if len(self.pending)>=100:raise HTTPException(503,'Login capacity reached')
            state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64);nonce=secrets.token_urlsafe(32)
            self.pending[state]={'verifier':verifier,'nonce':nonce,'expires':time.time()+300}
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        query=urlencode({'client_id':self.config.client_id,'redirect_uri':self.config.redirect_uri,'response_type':'code','scope':'openid','state':state,'nonce':nonce,'code_challenge':challenge,'code_challenge_method':'S256','prompt':'login'})
        response=RedirectResponse(self.endpoint('auth')+'?'+query,status_code=303)
        response.set_cookie('kw_login',state,max_age=300,httponly=True,secure=True,samesite='lax',path='/auth/callback')
        return response

    def callback(self,request,state,code):
        if not state or not code or len(code)>8192 or not secrets.compare_digest(state,request.cookies.get('kw_login','')):
            raise HTTPException(401,'Login state mismatch')
        with self.lock:
            self.prune();pending=self.pending.pop(state,None)
        if not pending:raise HTTPException(401,'Login expired')
        phase='token_exchange'
        try:
            res=self.client.post(self.endpoint('token'),data={'grant_type':'authorization_code','code':code,'redirect_uri':self.config.redirect_uri,'client_id':self.config.client_id,'client_secret':self.config.secret,'code_verifier':pending['verifier']})
            res.raise_for_status()
            if len(res.content)>128000:raise ValueError('Oversize token response')
            tokens=res.json()
            phase='id_token'
            identity=self.decode(tokens['id_token'],self.config.client_id,'id')
            phase='access_token'
            access=self.decode(tokens['access_token'],self.config.client_id,'access')
            phase='association'
            if identity.get('nonce')!=pending['nonce'] or identity['sub']!=access['sub']:raise ValueError('Token association mismatch')
            phase='role_mapping'
            role_claim=access.get('realm_access',{}).get('roles',[])
            roles=sorted({r[3:] for r in role_claim if isinstance(r,str) and r.startswith('kw-')}&ROLES)
            if not roles:raise ValueError('No application role')
            expiry=min(float(identity['exp']),float(access['exp']),time.time()+900)
        except Exception as exc:
            logging.getLogger(__name__).warning('OIDC login rejected at %s (%s; claim=%s)',phase,type(exc).__name__,exc.claim if isinstance(exc,jwt.MissingRequiredClaimError) and exc.claim in {'exp','iat','sub','iss','aud'} else '-')
            raise HTTPException(401,'Identity provider login failed') from None
        with self.lock:
            self.prune()
            if len(self.sessions)>=100:raise HTTPException(503,'Session capacity reached')
            self.sessions.pop(request.cookies.get('kw_session',''),None)
            sid=secrets.token_urlsafe(32)
            self.sessions[sid]={'sub':identity['sub'],'roles':roles,'csrf':secrets.token_urlsafe(32),'expires':expiry}
        response=RedirectResponse('/',status_code=303)
        response.delete_cookie('kw_login',path='/auth/callback',secure=True,httponly=True,samesite='lax')
        response.set_cookie('kw_session',sid,max_age=max(0,int(expiry-time.time())),httponly=True,secure=True,samesite='lax',path='/')
        return response

    def user(self,request):
        sid=request.cookies.get('kw_session','')
        with self.lock:
            self.prune();session=self.sessions.get(sid)
        if not session:raise HTTPException(401,'Authentication required')
        if request.method not in ('GET','HEAD','OPTIONS') and not secrets.compare_digest(session['csrf'],request.headers.get('x-csrf-token','')):
            raise HTTPException(403,'CSRF check failed')
        return session

    def routes(self,app):
        @app.get('/auth/login')
        def login():return self.login()
        @app.get('/auth/callback')
        def callback(request:Request,state:str='',code:str=''):return self.callback(request,state,code)
        @app.get('/auth/session')
        def session(request:Request):
            s=self.user(request);return {'roles':s['roles'],'csrf':s['csrf']}
        @app.post('/auth/logout')
        def logout(request:Request):
            self.user(request)
            with self.lock:self.sessions.pop(request.cookies.get('kw_session',''),None)
            response=JSONResponse({'status':'logged_out'})
            response.delete_cookie('kw_session',path='/',secure=True,httponly=True,samesite='lax')
            return response
