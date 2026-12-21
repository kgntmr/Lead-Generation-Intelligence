"""Private API: verified bearer JWT, roles, bounded company-only projections.
No external collection endpoints, arbitrary URLs or contact-value exposure.
"""
import os, json
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Depends, HTTPException, Query, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select, update, text
import jwt
from .store import Store, entities, claims
from .production_store import source_policies,jobs,audit_event
from .intelligence import accounts,dossier,search,signals,ACCOUNT_KINDS,PUBLIC_FIELDS
from .graph import company_neighbors
from . import title_research,demand,contact_queue,watchlists,publisher_discovery
from .titles import CONCEPTS
from . import sales_store

class SearchRequest(BaseModel):
    query:str=Field(min_length=2,max_length=200)
    limit:int=Field(default=20,ge=1,le=50)
class Review(BaseModel):
    decision:Literal['accepted','rejected','retracted']
    expected_status:str=Field(max_length=24)
    reason:str=Field(min_length=1,max_length=500)
class WatchRequest(BaseModel):
    request_id:str=Field(max_length=80)
    account_ids:list[str]=Field(min_length=1,max_length=100)
    person_id:str|None=Field(default=None,max_length=80)
    interval_days:Literal[0,7,14,30]=0
    lifetime_days:int=Field(default=60,ge=1,le=90)
class WatchCheck(BaseModel):
    request_key:str=Field(min_length=8,max_length=80)
class Suppression(BaseModel):
    entity_id:str=Field(max_length=80)
    reason:str=Field(min_length=1,max_length=200)


def create_app(store=None,*,issuer=None,audience=None,public_key=None,semantic=None,oidc_config=None,oidc_client=None,indexed=None,komova_config=None,komova_client=None,contact_reader=None,sales_projection=None):
    store=store or Store(create_schema=False)
    sales_only=os.environ.get('KW_SALES_WORKSPACE_ONLY')=='1'
    issuer=issuer or os.environ.get('KW_OIDC_ISSUER');audience=audience or os.environ.get('KW_OIDC_AUDIENCE');public_key=public_key or os.environ.get('KW_OIDC_PUBLIC_KEY')
    if semantic is None and os.environ.get('KW_LOCAL_MODEL_PATH'):
        from .semantic import load_local_scorer
        semantic=load_local_scorer(os.environ['KW_LOCAL_MODEL_PATH'],os.environ['KW_LOCAL_MODEL_SHA256'])
    from .oidc import Config, Sessions
    oidc_config=oidc_config or Config.from_env()
    sessions=Sessions(oidc_config,oidc_client) if oidc_config else None
    from .komova_auth import Config as KomovaConfig, Sessions as KomovaSessions
    komova_config=komova_config or KomovaConfig.from_env()
    if komova_config:
        if sessions:raise RuntimeError('Choose exactly one authentication mode')
        sessions=KomovaSessions(komova_config,komova_client)
    if not sales_only and contact_reader is None and os.environ.get('KW_CONTACT_READ_DATABASE_URL'):
        if os.environ.get('KW_CONTACT_PROCESSING_APPROVED')!='1':raise RuntimeError('Contact processing approval required')
        from .contact_access import open_reader
        contact_reader=open_reader(os.environ['KW_CONTACT_READ_DATABASE_URL'])
    if os.environ.get('KW_REQUIRE_PRODUCTION_AUTH')=='1':
        if not sessions or (oidc_config and oidc_config.allow_loopback) or store.engine.dialect.name!='postgresql':
            raise RuntimeError('Production requires HTTPS OIDC and PostgreSQL')
        with store.engine.connect() as c:
            from .deployment import check_runtime
            check_runtime(c)
    if indexed is None and os.environ.get('KW_INDEX_MODEL_PATH'):
        from .indexed_search import load_encoder
        model_id=os.environ['KW_INDEX_MODEL_SHA256']
        indexed=(model_id,load_encoder(os.environ['KW_INDEX_MODEL_PATH'],model_id))
    if sales_projection is None:
        if os.environ.get('KW_SALES_ENABLED')=='1':
            if os.environ.get('KW_CONTACT_PROCESSING_APPROVED')!='1' or not os.environ.get('KW_SALES_DATABASE_URL'):
                raise RuntimeError('Approved dedicated sales projection required')
            sales_projection=Store(os.environ['KW_SALES_DATABASE_URL'],create_schema=False)
            sales_store.check_sales_principal(sales_projection,store)
        elif store.engine.dialect.name=='sqlite' and os.environ.get('KW_REQUIRE_PRODUCTION_AUTH')!='1':
            sales_projection=store  # local/disposable fixtures, never production
    app=FastAPI(title='KomodoWorks Lead Intelligence',docs_url=None,redoc_url=None,openapi_url=None)
    bearer=HTTPBearer(auto_error=False)
    employee_auth=None
    if sales_only and komova_config and sales_projection is not None:
        from .sales_employee_auth import EmployeeSessions, COOKIE as EMPLOYEE_COOKIE
        employee_auth=EmployeeSessions(sales_projection,sessions)
        employee_auth.routes(app)
        sessions.routes(app,employee_auth=employee_auth)
    elif sessions:sessions.routes(app)
    @app.get('/auth/mode')
    def auth_mode():return {'mode':'komova_session' if komova_config else 'oidc_session' if sessions else 'legacy_bearer','employee_accounts':employee_auth is not None}
    def user(request:Request,auth:HTTPAuthorizationCredentials|None=Depends(bearer)):
        if employee_auth and EMPLOYEE_COOKIE in request.cookies:
            if not request.url.path.startswith('/v1/sales/'):raise HTTPException(403,'Sales workspace access required')
            return employee_auth.user(request)
        if sessions:return sales_store.scope_identity(store,sessions.user(request))
        if not all((issuer,audience,public_key)) or auth is None or len(auth.credentials)>8192:raise HTTPException(401,'Authentication required')
        try:
            data=jwt.decode(auth.credentials,public_key,algorithms=['RS256'],issuer=issuer,audience=audience,options={'require':['exp','iat','sub','iss','aud']})
            roles=data.get('roles',[])
            if not isinstance(roles,list) or not all(isinstance(x,str) for x in roles) or not isinstance(data['sub'],str) or not 1<=len(data['sub'])<=200:raise ValueError()
            if not set(roles)&{'owner','researcher','reviewer','sales','auditor'}:raise ValueError()
            return sales_store.scope_identity(store,data)
        except (jwt.PyJWTError,ValueError,TypeError):raise HTTPException(401,'Invalid token')
    def permit(*roles):
        def guard(u=Depends(user)):
            if not set(u['roles'])&set(roles):raise HTTPException(403,'Forbidden')
            return u
        return guard
    read=permit('owner','researcher','reviewer','sales','auditor','lead_user');reviewer=permit('owner','reviewer');owner=permit('owner')
    lead_access=permit('owner','lead_user') if komova_config else owner
    @app.middleware('http')
    async def security_headers(request,call_next):
        path=request.url.path
        public_paths={'/','/health','/ready','/auth/mode','/auth/login','/auth/callback','/auth/komova/login','/auth/session','/auth/logout','/auth/employee/login','/auth/employee/setup',
                      '/assets/sales.css','/assets/sales.js','/assets/sales-graph.css','/assets/sales-graph.js','/assets/kw-mark.png','/assets/kw-sora.woff2','/assets/kw-fraunces.woff2','/assets/kw-font-OFL.txt'}
        if sales_only and path not in public_paths and not path.startswith('/v1/sales/'):
            response=JSONResponse({'detail':'Not found'},status_code=404)
        else:response=await call_next(request)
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
    demand_role=permit('owner','researcher','sales','lead_user')
    from .wake import configured,dispatch
    def research_state(ident,actor):
        result=demand.status(store,actor,ident)
        research=contact_queue.state(store,ident)
        # A completed scan is not a completed lead request. No selected
        # companies means there is no permitted per-company research scope.
        if (result['state']=='completed' and not result['selected_companies']
                and research['state'] in {'not_requested','blocked_no_approved_sources'}):
            research={**research,'state':'blocked_no_companies',
                'blocker':result['selection_outcome'],
                'selection_retry_available':result['selection_retry_available']}
        if result.get('identity_v2'):
            # Put small research receipts before potentially large company lists in MCP.
            result={'id':ident,'state':result['state'],'research':research,**result}
        result['research']=research
        # The selector itself is always graph-based; the overall request can
        # subsequently execute live approved-source discovery. Report receipts,
        # not a configured flag, as evidence of actual external activity.
        result['selection_mode']=result['mode']
        live_collection=research.get('live_discovery') is True
        live_search=research.get('publisher_discovery',{}).get('live_queries_completed',0)>0
        result['live_discovery']=live_collection or live_search
        if live_collection:result['mode']='existing_graph_with_live_collection'
        elif live_search:result['mode']='existing_graph_with_live_publisher_search'
        return result
    def start_research(ident,u):
        actor=u['sub']
        try:selection=research_state(ident,actor)
        except KeyError:raise HTTPException(404,'Request unavailable') from None
        if selection.get('identity_v2'):
            if 'owner' not in u['roles']:
                raise HTTPException(403,'Private research requires owner access')
            if not title_research.approval() or contact_reader is None:
                raise HTTPException(503,'Private title research is not enabled')
        if selection['state']!='completed':raise HTTPException(409,'Finish company selection first')
        if not selection['selected_companies']:
            if selection['research']['state']!='blocked_no_companies':
                raise HTTPException(409,'No selected company scope for research')
            return selection['research']
        if not configured():raise HTTPException(503,'Research worker is not configured')
        try:contact_queue.request_wake(store,actor,ident)
        except KeyError:raise HTTPException(404,'Request unavailable') from None
        except (ValueError,PermissionError):raise HTTPException(409,'Request unavailable') from None
        try:dispatch(ident)
        except Exception:raise HTTPException(503,'Research request persisted; worker wake unavailable') from None
        return contact_queue.state(store,ident)
    @app.post('/v1/lead-requests/{ident}/research',status_code=202)
    def research(ident:str,u=Depends(lead_access)):
        return start_research(ident,u)
    @app.get('/v1/lead-requests/{ident}/research')
    def research_status(ident:str,u=Depends(lead_access)):
        try:return research_state(ident,u['sub'])['research']
        except KeyError:raise HTTPException(404,'Request unavailable') from None
    @app.post('/v1/lead-requests/{ident}/research-cancel')
    def research_cancel(ident:str,u=Depends(lead_access)):
        with store.engine.connect() as c:
            try:demand.find_request(c,u['sub'],ident)
            except KeyError:raise HTTPException(404,'Request unavailable') from None
        if not configured():raise HTTPException(503,'Research worker is not configured')
        try:dispatch(ident,'cancel')
        except Exception:raise HTTPException(503,'Worker cancellation unavailable') from None
        return contact_queue.state(store,ident)
    @app.get('/v1/lead-requests/{ident}/publisher-candidates')
    def publisher_candidates(ident:str,u=Depends(owner)):
        with store.engine.connect() as c:
            try:demand.find_request(c,u['sub'],ident)
            except KeyError:raise HTTPException(404,'Request unavailable') from None
        if contact_reader is None:raise HTTPException(503,'Private source reader not configured')
        with contact_reader.engine.connect() as c:
            return {'items':publisher_discovery.proposals(contact_reader,c,ident),'collection_requires_source_approval':True}
    @app.get('/v1/watchlists')
    def watches(u=Depends(owner)):return {'items':watchlists.list_watches(store,u['sub'])}
    @app.get('/v1/watchlists/{ident}/events')
    def watch_events(ident:str,u=Depends(owner)):
        if contact_reader is None:raise HTTPException(503,'Private contact reader not configured')
        with store.engine.connect() as c:
            try:watch=watchlists.get(c,u['sub'],ident)
            except KeyError:raise HTTPException(404,'Watch unavailable') from None
        return watchlists.reviewed_events(contact_reader,watch)
    @app.post('/v1/watchlists',status_code=201)
    def create_watch(body:WatchRequest,u=Depends(owner)):
        if body.person_id:
            data=contacts(body.request_id,u)
            if not any(x['canonical_person_id']==body.person_id and x['canonical_company_id'] in body.account_ids for x in data['items']):raise HTTPException(403,'Professional outside reviewed request scope')
        try:return {'id':watchlists.create(store,u['sub'],body.request_id,body.account_ids,body.person_id,interval_days=body.interval_days,lifetime_days=body.lifetime_days)}
        except KeyError:raise HTTPException(404,'Request unavailable') from None
        except (ValueError,PermissionError):raise HTTPException(409,'Invalid watch scope') from None
    @app.post('/v1/watchlists/{ident}/check',status_code=202)
    def check_watch(ident:str,body:WatchCheck,u=Depends(owner)):
        try:rid=watchlists.check_now(store,u['sub'],ident,body.request_key)
        except KeyError:raise HTTPException(404,'Watch unavailable') from None
        except (ValueError,PermissionError):raise HTTPException(409,'Watch unavailable') from None
        if configured():
            try:dispatch(rid)
            except Exception:raise HTTPException(503,'Watch check saved; worker dispatch unavailable') from None
        return {'request_id':rid,'research':contact_queue.state(store,rid)}
    @app.post('/v1/watchlists/{ident}/pause')
    def pause_watch(ident:str,u=Depends(owner)):
        try:watchlists.pause(store,u['sub'],ident)
        except KeyError:raise HTTPException(404,'Watch unavailable') from None
        except PermissionError:raise HTTPException(409,'Watch unavailable') from None
        return {'state':'paused'}
    @app.post('/v1/watchlists/{ident}/cancel')
    def cancel_watch(ident:str,u=Depends(owner)):
        try:rid=watchlists.stop(store,u['sub'],ident)
        except KeyError:raise HTTPException(404,'Watch unavailable') from None
        result={'state':'cancelled','research':None}
        if rid:
            r=contact_queue.state(store,rid)
            if r['state'] in {'pending','running','queued','discovering'} or r.get('jobs',{}).get('queued') or r.get('jobs',{}).get('running'):
                if not configured():raise HTTPException(503,'Watch stopped; active research cancellation requires worker')
                try:dispatch(rid,'cancel')
                except Exception:raise HTTPException(503,'Watch stopped; active research cancellation unavailable') from None
                r=contact_queue.state(store,rid)
            result['research']=r
        return result
    @app.post('/v1/watchlists/{ident}/delete')
    def delete_watch(ident:str,u=Depends(owner)):
        try:watchlists.remove(store,u['sub'],ident)
        except KeyError:raise HTTPException(404,'Watch unavailable') from None
        except PermissionError:raise HTTPException(409,'Cancel active watch research before deletion') from None
        return {'state':'deleted'}
    taxonomy_index=None
    if os.environ.get('KW_TITLE_TAXONOMY_PATH'):
        import hashlib
        raw=Path(os.environ['KW_TITLE_TAXONOMY_PATH']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=os.environ.get('KW_TITLE_TAXONOMY_SHA256'):raise RuntimeError('Taxonomy hash mismatch')
        taxonomy_index=json.loads(raw)
    @app.get('/v1/title-vocabulary')
    def vocabulary(q:str=Query('',max_length=120),u=Depends(read)):
        from .taxonomy import search as title_search
        return {'items':title_search(taxonomy_index,q) if taxonomy_index else [],'version':taxonomy_index['version'] if taxonomy_index else None}
    @app.get('/v1/titles')
    def title_options(u=Depends(read)):return {'items':list(CONCEPTS.values()),'taxonomy':'curated_seed'}
    @app.get('/v1/lead-requests')
    def list_requests(limit:int=Query(default=5,ge=1,le=10),u=Depends(demand_role)):
        return demand.recent_requests(store,u['sub'],limit)
    @app.post('/v1/lead-requests',status_code=202)
    def create_request(body:demand.LeadRequest,u=Depends(demand_role)):
        if body.identity_v2:
            if 'owner' not in u['roles']:
                raise HTTPException(403,'Private research requires owner access')
            if not title_research.approval() or contact_reader is None or not configured():
                raise HTTPException(503,'Private title research is not enabled')
        if body.person_id:
            # Individual watch requests are created through the existing
            # reviewed watch workflow; arbitrary scoped IDs are not accepted.
            raise HTTPException(403,'Professional scope requires an approved watch')
        try:return {'id':demand.submit(store,u['sub'],body)}
        except ValueError as exc:
            # Only the fixed admission reasons are shown; they describe the
            # caller's own requests or the shared total, never another account.
            reason=str(exc) if str(exc) in demand.SUBMIT_REFUSALS else 'Request conflict or capacity limit'
            raise HTTPException(409,reason) from None
    def title_rows(ident,u,state):
        if (not state.get('identity_v2') or 'owner' not in u['roles'] or contact_reader is None
                or state['research']['state']=='cancelled' or not title_research.approval()):
            return None
        ids={r['id'] for r in state['qualified']+state['provisional']}
        return title_research.projected(contact_reader,ident,ids)

    def title_counts(ident,u,state):
        progress=state['research'].get('title_research')
        if not progress:
            return state
        if state['research']['state']=='cancelled':
            progress['state']='cancelled'
            return state
        rows=title_rows(ident,u,state)
        if rows is None:
            progress['state']='unavailable'
        else:
            for section in ('main','executive_fallback','operations_fallback'):
                progress['matches' if section=='main' else section]=sum(r['section']==section for r in rows)
            progress['predicted_emails']=sum(bool(r['predicted']) for r in rows)
            progress['published_emails']=sum(bool(r['published']) for r in rows)
        return state

    @app.get('/v1/lead-requests/{ident}')
    def request_status(ident:str,u=Depends(demand_role)):
        try:return title_counts(ident,u,research_state(ident,u['sub']))
        except KeyError:raise HTTPException(404,'Request unavailable')
    @app.post('/v1/lead-requests/{ident}/advance')
    def request_advance(ident:str,u=Depends(demand_role)):
        try:
            advanced=demand.step(store,u['sub'],ident)
            r=research_state(ident,u['sub'])
            research_state_now=r['research']['state']
            should_wake=research_state_now=='not_requested' or (advanced and research_state_now=='blocked_no_approved_sources')
            if r['state']=='completed' and r['selected_companies'] and set(u['roles'])&{'owner','lead_user'} and configured() and should_wake:
                try:r['research']=start_research(ident,u)
                except HTTPException as exc:
                    r['research']={**contact_queue.state(store,ident),'wake_error':'worker_dispatch_unavailable' if exc.status_code==503 else 'worker_request_rejected'}
            return title_counts(ident,u,r)
        except KeyError:raise HTTPException(404,'Request unavailable')
    def request_change(ident:str,action:Literal['cancel','resume'],u):
        try:
            demand.change(store,u['sub'],ident,action)
            return research_state(ident,u['sub'])
        except KeyError:raise HTTPException(404,'Request unavailable')
        except ValueError:raise HTTPException(409,'Invalid state transition')
    @app.post('/v1/lead-requests/{ident}/cancel')
    def request_cancel(ident:str,u=Depends(demand_role)):return request_change(ident,'cancel',u)
    @app.post('/v1/lead-requests/{ident}/resume')
    def request_resume(ident:str,u=Depends(demand_role)):return request_change(ident,'resume',u)
    @app.get('/v1/lead-requests/{ident}/email-intelligence')
    def email_research(ident:str,include_graph:bool=False,u=Depends(owner)):
        from .email_intelligence import enabled,project,locked
        from .email_evidence_graph import build
        if not enabled() or contact_reader is None:raise HTTPException(503,'Private email research unavailable')
        with store.engine.connect() as c:
            try:record=demand.find_request(c,u['sub'],ident)
            except KeyError:raise HTTPException(404,'Request unavailable') from None
            body=demand.LeadRequest.model_validate_json(record['request_json'])
            if 'email' not in body.target_fields:raise HTTPException(403,'Email research not selected for this request')
            ids=c.execute(select(demand.results.c.entity_id).where(demand.results.c.request_id==ident).limit(200)).scalars().all()
        with contact_reader.engine.begin() as c:
            locked(c)
            items=[]
            for eid in ids:
                try:
                    item=project(contact_reader,c,eid,body,include_mailbox=True)
                    if include_graph:item['evidence_graph']=build(contact_reader,c,item,ident)
                    items.append(item)
                except ValueError:items.append({'company_id':eid,'status':'evidence_budget_exhausted','people':[]})
        return {'items':items,'mode':'reviewed_graph_research','inferences_are_not_contact_addresses':True}
    @app.get('/v1/lead-requests/{ident}/contacts')
    def contacts(ident:str,u=Depends(lead_access),decision_makers_only:bool=False):
        if contact_reader is None:raise HTTPException(503,'Professional data processing is not enabled')
        with store.engine.connect() as c:
            try:record=demand.find_request(c,u['sub'],ident)
            except KeyError:raise HTTPException(404,'Request unavailable')
            body=demand.LeadRequest.model_validate_json(record['request_json'])
            ids=c.execute(select(demand.results.c.entity_id).where(demand.results.c.request_id==ident).limit(200)).scalars().all()
        from .contact_export import project_company, has_individual_route
        if decision_makers_only:
            # Recheck the original request's size, sector and suppression filters.
            ids=[a['id'] for a in demand.status(store,u['sub'],ident)['qualified']]
        items=[]
        with contact_reader.engine.begin() as c:
            if c.dialect.name=='postgresql':
                c.execute(text('SELECT pg_advisory_xact_lock(726104018)'))
                c.execute(text('SELECT pg_advisory_xact_lock(726104022)'))
            for eid in ids:items.extend(project_company(contact_reader,c,eid,body,ident))
        if decision_makers_only:
            items=[row for row in items if row['company_qualification_status']=='qualified'
                   and has_individual_route(row)]
        return {'items':items,'mode':'reviewed_graph','live_discovery':False}
    @app.post('/v1/lead-requests/{ident}/export')
    def export_contacts(ident:str,u=Depends(lead_access),decision_makers_only:bool=False):
        from .contact_export import render_csv
        from fastapi.responses import Response
        data=contacts(ident,u,decision_makers_only)
        return Response(render_csv(data['items']),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="komodoworks-leads.csv"'})
    def spreadsheet_response(ident,u,decision_makers_only=False):
        from .spreadsheet_export import render_xlsx,MIME
        from .store import now
        from fastapi.responses import Response
        try:state=research_state(ident,u['sub'])
        except KeyError:raise HTTPException(404,'Request unavailable') from None
        data=contacts(ident,u,decision_makers_only)
        research_rows=None if decision_makers_only else title_rows(ident,u,state)
        try:
            body=render_xlsx(data['items'],{'request_id':ident,'state':state['state'],
                'research_state':state.get('research',{}).get('state','unknown'),
                'target':state['target'],'generated_at':now()},research_rows=research_rows)
        except ValueError:raise HTTPException(422,'Reviewed spreadsheet exceeds format limits') from None
        return Response(body,media_type=MIME,headers={'Content-Disposition':'attachment; filename="komodoworks-leads.xlsx"'})
    @app.get('/v1/lead-requests/{ident}/spreadsheet')
    def export_spreadsheet(ident:str,u=Depends(lead_access),decision_makers_only:bool=False):
        return spreadsheet_response(ident,u,decision_makers_only)
    if not sales_only and os.environ.get('KW_MCP_ENABLED')=='1':
        from .mcp_transport import attach
        from . import sales_studio
        def mcp_auth(request:Request,auth:HTTPAuthorizationCredentials|None=Depends(bearer)):
            u=sales_store.scope_identity(store,sessions.mcp_user(request)) if komova_config else user(request,auth)
            if not set(u['roles'])&({'owner','lead_user'} if komova_config else {'owner'}):raise HTTPException(403,'Forbidden')
            return u
        @app.get('/mcp/lead-requests/{ident}/spreadsheet')
        def mcp_spreadsheet(ident:str,u=Depends(mcp_auth)):
            return spreadsheet_response(ident,u)
        attach(app,mcp_auth,create=create_request,advance=request_advance,status=request_status,list_requests=list_requests,
               contacts=contacts,research=research,cancel=research_cancel,titles=title_options,
               title_enabled=lambda: bool(contact_reader is not None and configured() and title_research.approval()),
               studio=(lambda u:sales_studio.config(sales_projection,u),lambda u:sales_studio.listing(sales_projection,u),
                       lambda u,job,background:sales_studio.run(sales_projection,u,job,background)) if sales_projection is not None else None)
    from .sales_api import attach as attach_sales
    attach_sales(app,sales_projection,user,sales_only=sales_only,employee_accounts=employee_auth is not None)
    static=Path(__file__).parent/'static';app.mount('/assets',StaticFiles(directory=static),name='assets')
    @app.get('/')
    def index():return FileResponse(static/'sales.html')
    if not sales_only:
        @app.get('/research')
        def research_page():return FileResponse(static/'index.html')
    return app
