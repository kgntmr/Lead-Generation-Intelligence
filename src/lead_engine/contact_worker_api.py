"""Private wake-only worker. No idle database polling, no public endpoints."""
import os,threading
from fastapi import FastAPI,BackgroundTasks,HTTPException,Request
from pydantic import BaseModel,Field
from sqlalchemy import text
from .store import Store
from .contact_queue import enqueue,run_request,cancel,begin_discovery
from .wake import authorised

class Command(BaseModel):
    request_id:str=Field(max_length=80)

def create_app(store=None,secret=None,fetcher=None):
    secret=secret or os.environ.get('KW_RESEARCH_WAKE_SECRET','')
    if len(secret)<32:raise RuntimeError('Private wake secret required')
    search_approval=None
    if store is None:
        if os.environ.get('KW_CONTACT_PROCESSING_APPROVED')!='1':raise RuntimeError('Professional data processing approval required')
        from .publisher_discovery import Approval
        search_approval=Approval.from_env()  # Fail closed for invalid live search policy.
        store=Store(create_schema=False)
        if store.engine.dialect.name!='postgresql':raise RuntimeError('PostgreSQL required')
        with store.engine.connect() as c:
            ok=c.execute(text("""SELECT NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)
                AND pg_has_role(current_user,'kw_contact_worker','MEMBER')
                AND NOT pg_has_role(current_user,'kw_api','MEMBER')
                AND NOT pg_has_role(current_user,'kw_worker','MEMBER')
                AND NOT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND pg_has_role(current_user,tableowner,'MEMBER'))
                AND NOT has_column_privilege(current_user,'public.claims','status','UPDATE')
                FROM pg_roles WHERE rolname=current_user""")).scalar_one()
            if not ok:raise RuntimeError('Unsafe contact worker principal')
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    lock=threading.Lock()
    def verify(request,action,body):
        if not authorised(secret,action,body.request_id,request.headers.get('x-kw-wake-timestamp',''),request.headers.get('x-kw-wake-signature','')):
            raise HTTPException(403,'Invalid service identity')
    def execute(ident):
        try:run_request(store,ident,fetcher=fetcher,search_approval=search_approval)
        except Exception:
            # Durable jobs/receipts retained. No raw contact or exception values in logs.
            pass
        finally:lock.release()
    @app.get('/health')
    def health():return {'status':'alive'}
    @app.post('/internal/run',status_code=202)
    def run(body:Command,request:Request,background:BackgroundTasks):
        verify(request,'run',body)
        if not lock.acquire(blocking=False):raise HTTPException(503,'Worker busy; retry persisted request')
        try:
            if search_approval is not None:begin_discovery(store,body.request_id)
            else:enqueue(store,body.request_id)
        except Exception:
            lock.release();raise HTTPException(409,'Request unavailable') from None
        background.add_task(execute,body.request_id)
        return {'status':'accepted'}
    @app.post('/internal/cancel',status_code=202)
    def stop(body:Command,request:Request):
        verify(request,'cancel',body);cancel(store,body.request_id);return {'status':'cancelled'}
    return app
