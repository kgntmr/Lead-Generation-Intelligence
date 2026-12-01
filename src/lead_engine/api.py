"""Private API: verified bearer JWT, roles, bounded company-only projections.
No external collection endpoints, arbitrary URLs or contact-value exposure.
"""
import os, json
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Depends, HTTPException, Query, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select, update, text
import jwt
from .store import Store, entities, claims
from .production_store import source_policies,jobs,audit_event
from .intelligence import accounts,dossier,search,signals,ACCOUNT_KINDS,PUBLIC_FIELDS
from .graph import company_neighbors
from . import demand
from .titles import CONCEPTS

class SearchRequest(BaseModel):
    query:str=Field(min_length=2,max_length=200)
    limit:int=Field(default=20,ge=1,le=50)
class Review(BaseModel):
    decision:Literal['accepted','rejected','retracted']
    expected_status:str=Field(max_length=24)
    reason:str=Field(min_length=1,max_length=500)
class Suppression(BaseModel):
    entity_id:str=Field(max_length=80)
    reason:str=Field(min_length=1,max_length=200)


def create_app(store=None,*,issuer=None,audience=None,public_key=None,semantic=None,oidc_config=None,oidc_client=None,indexed=None):
    store=store or Store(create_schema=False)
    issuer=issuer or os.environ.get('KW_OIDC_ISSUER');audience=audience or os.environ.get('KW_OIDC_AUDIENCE');public_key=public_key or os.environ.get('KW_OIDC_PUBLIC_KEY')
    if semantic is None and os.environ.get('KW_LOCAL_MODEL_PATH'):
        from .semantic import load_local_scorer
        semantic=load_local_scorer(os.environ['KW_LOCAL_MODEL_PATH'],os.environ['KW_LOCAL_MODEL_SHA256'])
    from .oidc import Config, Sessions
    oidc_config=oidc_config or Config.from_env()
    sessions=Sessions(oidc_config,oidc_client) if oidc_config else None
    if os.environ.get('KW_REQUIRE_PRODUCTION_AUTH')=='1':
        if not sessions or oidc_config.allow_loopback or store.engine.dialect.name!='postgresql':
            raise RuntimeError('Production requires HTTPS OIDC and PostgreSQL')
        with store.engine.connect() as c:
            from .deployment import check_runtime
            check_runtime(c)
    if indexed is None and os.environ.get('KW_INDEX_MODEL_PATH'):
        from .indexed_search import load_encoder
        model_id=os.environ['KW_INDEX_MODEL_SHA256']
        indexed=(model_id,load_encoder(os.environ['KW_INDEX_MODEL_PATH'],model_id))
    app=FastAPI(title='KomodoWorks Lead Intelligence',docs_url=None,redoc_url=None,openapi_url=None)
    bearer=HTTPBearer(auto_error=False)
    if sessions:sessions.routes(app)
    @app.get('/auth/mode')
    def auth_mode():return {'mode':'oidc_session' if sessions else 'legacy_bearer'}
    def user(request:Request,auth:HTTPAuthorizationCredentials|None=Depends(bearer)):
        if sessions:return sessions.user(request)
        if not all((issuer,audience,public_key)) or auth is None or len(auth.credentials)>8192:raise HTTPException(401,'Authentication required')
        try:
            data=jwt.decode(auth.credentials,public_key,algorithms=['RS256'],issuer=issuer,audience=audience,options={'require':['exp','iat','sub','iss','aud']})
            roles=data.get('roles',[])
            if not isinstance(roles,list) or not all(isinstance(x,str) for x in roles) or not isinstance(data['sub'],str) or not 1<=len(data['sub'])<=200:raise ValueError()
            if not set(roles)&{'owner','researcher','reviewer','sales','auditor'}:raise ValueError()
            return data
        except (jwt.PyJWTError,ValueError,TypeError):raise HTTPException(401,'Invalid token')
    def permit(*roles):
        def guard(u=Depends(user)):
            if not set(u['roles'])&set(roles):raise HTTPException(403,'Forbidden')
            return u
        return guard
    read=permit('owner','researcher','reviewer','sales','auditor');reviewer=permit('owner','reviewer');owner=permit('owner')
    @app.middleware('http')
    async def security_headers(request,call_next):
        response=await call_next(request)
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"})
        return response
    @app.get('/health')
    def health():return {'status':'alive'}
    @app.get('/ready')
    def ready():
        try:
            with store.engine.connect() as c:
                c.execute(text('SELECT 1'))
                if os.environ.get('KW_REQUIRE_PRODUCTION_AUTH')=='1':
                    from .deployment import check_runtime
                    check_runtime(c)
            return {'status':'ready'}
        except Exception:raise HTTPException(503,'Database unavailable')
    @app.get('/v1/accounts')
    def list_accounts(limit:int=Query(50,ge=1,le=100),after:str=Query('',max_length=80),u=Depends(read)):
        with store.engine.connect() as c:
            rows=accounts(c,limit+1,after);return {'items':[dict(r) for r in rows[:limit]],'next':rows[limit-1]['id'] if len(rows)>limit else None}
    @app.get('/v1/accounts/{ident}')
    def account(ident:str,u=Depends(read)):
        with store.engine.connect() as c:
            result=dossier(store,c,ident)
            if not result:raise HTTPException(404,'Account not found')
            return result
    @app.get('/v1/accounts/{ident}/graph')
    def graph(ident:str,u=Depends(read)):
        with store.engine.connect() as c:
            if not dossier(store,c,ident):raise HTTPException(404,'Account not found')
            return {'relationships':company_neighbors(store,c,ident)}
    @app.get('/v1/accounts/{ident}/signals')
    def account_signals(ident:str,u=Depends(read)):
        with store.engine.connect() as c:
            if not dossier(store,c,ident):raise HTTPException(404,'Account not found')
            return {'items':signals(store,c,ident)}
    @app.post('/v1/search')
    def find(body:SearchRequest,u=Depends(read)):
        with store.engine.begin() as c:
            if indexed:
                from .indexed_search import rank_hybrid
                model_id,encoder=indexed
                return {'items':rank_hybrid(c,body.query,encoder([body.query])[0],model_id,body.limit),'mode':'indexed_hybrid_exact'}
            return {'items':search(store,c,body.query,body.limit,semantic=semantic),'mode':'bounded_hybrid' if semantic else 'bounded_lexical'}
    @app.post('/v1/claims/{ident}/reviews')
    def review(ident:str,body:Review,u=Depends(reviewer)):
        with store.engine.begin() as c:
            q=select(claims).where(claims.c.id==ident)
            if c.dialect.name=='postgresql':q=q.with_for_update()
            row=c.execute(q).mappings().first()
            if not row or store.blocked(c,row['subject_id'],row['object_id']):raise HTTPException(404,'Claim not found')
            if row['predicate'] not in PUBLIC_FIELDS|{'supplies','distributes_for','part_of','operates_as','represents_buying_account'}:raise HTTPException(403,'Restricted claim review')
            kinds=c.execute(select(entities.c.kind).where(entities.c.id.in_([i for i in [row['subject_id'],row['object_id']] if i]))).scalars().all()
            if any(k not in ACCOUNT_KINDS for k in kinds):raise HTTPException(403,'Restricted claim review')
            if row['status']!=body.expected_status:raise HTTPException(409,'Claim changed')
            try:store.review(c,ident,body.decision)
            except (ValueError,PermissionError):raise HTTPException(409,'Review rejected')
            audit_event(c,u['sub'],'review:'+body.decision,ident)
        return {'status':body.decision}
    @app.post('/v1/suppressions')
    def suppress(body:Suppression,u=Depends(owner)):
        with store.engine.begin() as c:
            if not c.execute(select(entities.c.id).where(entities.c.id==body.entity_id)).first():raise HTTPException(404,'Entity not found')
            store.suppress(c,body.entity_id,'operator_suppression');audit_event(c,u['sub'],'suppress',body.entity_id)
        return {'status':'suppressed','deletion_completed':False}
    @app.get('/v1/sources')
    def source_health(u=Depends(permit('owner','auditor','researcher'))):
        with store.engine.connect() as c:return {'items':[dict(r) for r in c.execute(select(source_policies.c.id,source_policies.c.source_id,source_policies.c.enabled,source_policies.c.expires_at,source_policies.c.last_success,source_policies.c.next_due).limit(200)).mappings()]}
    @app.get('/v1/jobs')
    def job_health(u=Depends(permit('owner','auditor','researcher'))):
        with store.engine.connect() as c:return {'items':[dict(r) for r in c.execute(select(jobs.c.id,jobs.c.state,jobs.c.attempts,jobs.c.error_code).order_by(jobs.c.created_at.desc()).limit(100)).mappings()]}
    demand_role=permit('owner','researcher','sales')
    @app.get('/v1/titles')
    def title_options(u=Depends(read)):return {'items':list(CONCEPTS.values()),'taxonomy':'curated_seed'}
    @app.post('/v1/lead-requests',status_code=202)
    def create_request(body:demand.LeadRequest,u=Depends(demand_role)):
        try:return {'id':demand.submit(store,u['sub'],body)}
        except ValueError:raise HTTPException(409,'Request conflict or capacity limit')
    @app.get('/v1/lead-requests/{ident}')
    def request_status(ident:str,u=Depends(demand_role)):
        try:return demand.status(store,u['sub'],ident)
        except KeyError:raise HTTPException(404,'Request unavailable')
    @app.post('/v1/lead-requests/{ident}/advance')
    def request_advance(ident:str,u=Depends(demand_role)):
        try:
            demand.step(store,u['sub'],ident)
            return demand.status(store,u['sub'],ident)
        except KeyError:raise HTTPException(404,'Request unavailable')
    @app.post('/v1/lead-requests/{ident}/{action}')
    def request_change(ident:str,action:Literal['cancel','resume'],u=Depends(demand_role)):
        try:
            demand.change(store,u['sub'],ident,action)
            return demand.status(store,u['sub'],ident)
        except KeyError:raise HTTPException(404,'Request unavailable')
        except ValueError:raise HTTPException(409,'Invalid state transition')
    static=Path(__file__).parent/'static';app.mount('/assets',StaticFiles(directory=static),name='assets')
    @app.get('/')
    def index():return FileResponse(static/'index.html')
    return app
