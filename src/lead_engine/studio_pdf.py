"""Private, bounded company PDF extraction transport; no database or model credentials."""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
from dataclasses import dataclass, field

import httpx
from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from . import studio_web as web
from .discovery_scope import clean_url

MAX_REQUEST=1_400_000
MAX_RESPONSE=32_768
ENDPOINTS={'http://studio-document:8000','http://studio-document.railway.internal:8000'}
PAGE_LABEL=re.compile(r'page (?:[1-9]|[1-3][0-9]|40)(?: \(OCR; review required\))?')

@dataclass(frozen=True)
class Config:
    endpoint:str
    secret:str=field(repr=False)

def valid_secret(value):
    return isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_-]{32,128}',value) is not None

def configured():
    endpoint=os.getenv('KW_STUDIO_PDF_ENDPOINT','')
    secret=os.getenv('KW_STUDIO_PDF_SECRET','')
    return Config(endpoint,secret) if endpoint in ENDPOINTS and valid_secret(secret) else None

def validate_facts(items,raw,url):
    """Treat the private parser response as untrusted; reconstruct provenance."""
    if not isinstance(items,list) or len(items)>web.MAX_FACTS:raise ValueError('Invalid PDF facts')
    facts=[]
    for item in items:
        if not isinstance(item,dict) or not isinstance(item.get('page'),str) or not PAGE_LABEL.fullmatch(item['page']):
            raise ValueError('Invalid PDF locator')
        field=item.get('field')
        if field in ('employees','revenue_eur'):
            if set(item)!={'page','field','low','high'} or not web.numbers({'minValue':item['low'],'maxValue':item['high']},1_000_000 if field=='employees' else 10**12):
                raise ValueError('Invalid PDF bounds')
        elif field=='erp_product':
            if set(item)!={'page','field','value'} or item['value'] not in web.ERP_PRODUCTS.values():
                raise ValueError('Invalid PDF technology')
        else:raise ValueError('Unsupported PDF field')
        fact=item|{'source':url,'sha256':hashlib.sha256(raw).hexdigest(),
                   'method':'pdf_first_party_statement','period':'unknown'}
        if fact not in facts:facts.append(fact)
    return facts

def extract(config,raw,url,company,*,transport=None,timeout=30):
    if config!=configured() or not raw.startswith(b'%PDF-') or len(raw)>web.MAX_PAGE:
        raise ValueError('PDF extraction unavailable')
    if not 0<timeout<=30:raise ValueError('PDF deadline')
    body={'pdf':base64.b64encode(raw).decode('ascii'),'company':company,'source':url}
    import time
    deadline=time.monotonic()+timeout
    with httpx.Client(timeout=httpx.Timeout(timeout,connect=min(timeout,3)),follow_redirects=False,trust_env=False,transport=transport) as client:
        with client.stream('POST',config.endpoint+'/extract',json=body,headers={'Authorization':'Bearer '+config.secret,'Accept-Encoding':'identity'}) as response:
            if response.status_code!=200 or response.headers.get('content-encoding','identity')!='identity':raise ValueError('PDF worker unavailable')
            result=bytearray()
            for chunk in response.iter_raw():
                result.extend(chunk)
                if len(result)>MAX_RESPONSE or time.monotonic()>deadline:raise ValueError('PDF response limit')
    return validate_facts(json.loads(result),raw,url)

def create_app(*,secret=None,parser=None):
    """Deploy only on private networking, with the shared parser secret only."""
    from .document_sandbox import protect_worker_memory,parse_document
    secret=secret if secret is not None else os.getenv('KW_STUDIO_PDF_SECRET','')
    if not valid_secret(secret):raise RuntimeError('Private PDF secret required')
    if parser is None:protect_worker_memory()
    parser=parser or parse_document
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    lock=threading.Lock()
    @app.get('/health')
    def health():return {'status':'alive'}
    @app.post('/extract')
    async def parse(request:Request):
        auth=request.headers.get('authorization','')
        if not hmac.compare_digest(auth.encode(),('Bearer '+secret).encode()):raise HTTPException(403,'Invalid service identity')
        if not lock.acquire(blocking=False):raise HTTPException(503,'PDF worker busy')
        try:
            # Do not let slow uploads monopolise the parser or cause unbounded buffering.
            import asyncio
            async def read():
                data=bytearray()
                async for chunk in request.stream():
                    data.extend(chunk)
                    if len(data)>MAX_REQUEST:raise HTTPException(413,'PDF request limit')
                return data
            try:data=await asyncio.wait_for(read(),timeout=5)
            except asyncio.TimeoutError:raise HTTPException(408,'PDF request deadline') from None
            try:
                payload=json.loads(data)
                if not isinstance(payload,dict) or set(payload)!={'pdf','company','source'}:raise ValueError()
                company=payload['company'];url=payload['source']
                if not isinstance(company,str) or not web.COMPANY_NAME.fullmatch(company) or not web.name_key(company) or not isinstance(url,str) or clean_url(url)!=url or len(url)>1024:raise ValueError()
                raw=base64.b64decode(payload['pdf'],validate=True)
                if len(raw)>web.MAX_PAGE or not raw.startswith(b'%PDF-'):raise ValueError()
                facts=await run_in_threadpool(lambda:web.extract_pdf(raw,url,company,parser=parser))
                compact=[{k:v for k,v in f.items() if k in ('page','field','low','high','value')} for f in facts]
                validate_facts(compact,raw,url)
                return compact
            except (ValueError,TypeError,KeyError,PermissionError,RecursionError):raise HTTPException(422,'PDF extraction rejected') from None
        finally:lock.release()
    return app
