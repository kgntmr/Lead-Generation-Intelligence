"""Small stateless Streamable HTTP MCP adapter for authenticated research tools.

Protocol revisions supported: 2025-03-26, 2025-06-18, 2025-11-25.
No external URL, arbitrary SQL, contact approval, or provider bypass tool.
All operations call the existing authenticated route/service functions.
"""
import json,re,os
from fastapi import BackgroundTasks,Depends,HTTPException,Request
from fastapi.responses import JSONResponse,Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from .demand import LeadRequest

VERSIONS=('2025-03-26','2025-06-18','2025-11-25')
ORIGIN='https://leads.komodoworks.com'
ID_SCHEMA={'type':'object','properties':{'request_id':{'type':'string','pattern':'^lead_request:[a-f0-9]{32}$'}},'required':['request_id'],'additionalProperties':False}
CONTACT_SCHEMA={**ID_SCHEMA,'properties':{**ID_SCHEMA['properties'],'offset':{'type':'integer','minimum':0,'maximum':600},'limit':{'type':'integer','minimum':1,'maximum':5}}}

def attach(app,authenticate,*,create,advance,status,contacts,research,cancel,titles,list_requests,title_enabled=lambda:False,studio=None):
    tools=[
        {'name':'list_lead_requests','description':'Recover your own recent lead request IDs and selection parameters without creating or changing requests. Newest creation first; limit 1-10, default 5. Match the intended request before resuming; never guess an ID.','inputSchema':{'type':'object','properties':{'limit':{'type':'integer','minimum':1,'maximum':10}},'additionalProperties':False}},
        {'name':'generate_leads','description':'Create a user-scoped lead request and advance existing-graph company selection. Supply a unique request_key (8-80 letters/digits/_/-), count (1-100), sectors (manufacturing, wholesale, distribution) and curated title_ids from list_titles. Use query only for additional company keywords; omit generic sector/country phrasing. Free approved sources only.','inputSchema':LeadRequest.model_json_schema()},
        {'name':'advance_leads','description':'Advance an existing owned request by one bounded batch. If a previously empty scan can resume after the graph has been seeded (selection_retry_available=true), advance the same ID; never create a duplicate.','inputSchema':ID_SCHEMA},
        {'name':'lead_status','description':'Get owned request status, selection_outcome, selection_retry_available, limitations and stage errors. completed refers to the graph scan, not successful lead delivery.','inputSchema':ID_SCHEMA},
        {'name':'reviewed_contacts','description':'Read reviewed contacts and company fallbacks for an owned request. For chat/CRM use offset=0, limit=1-5, then follow next_offset until null. Distinguish company fallbacks from personal contacts. No inferred email is treated as observed.','inputSchema':CONTACT_SCHEMA},
        {'name':'start_research','description':'Request a finite approved-source worker wake for selected companies. blocked_no_companies means seed or selection is needed; blocked_no_approved_sources means owner-reviewed source activation is needed. This tool cannot approve new sources.','inputSchema':ID_SCHEMA},
        {'name':'cancel_research','description':'Cancel the owned research request.','inputSchema':ID_SCHEMA},
        {'name':'list_titles','description':'List available curated title concepts.','inputSchema':{'type':'object','properties':{},'additionalProperties':False}},
    ]
    def rpc_error(ident,code,message):
        return JSONResponse({'jsonrpc':'2.0','id':ident,'error':{'code':code,'message':message}})
    def dispatch(message,u,background):
        ident=message.get('id')
        method=message['method'];params=message.get('params',{})
        if method=='initialize':
            wanted=params.get('protocolVersion')
            result={'protocolVersion':wanted if wanted in VERSIONS else VERSIONS[-1],'capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'KomodoWorks Contact Intelligence','version':'0.5.0'}}
        elif method=='ping':result={}
        elif method=='tools/list':
            from copy import deepcopy
            advertised=deepcopy(tools)
            generator=next(t for t in advertised if t['name']=='generate_leads')
            if 'owner' in u['roles'] and title_enabled():
                generator['description']=('For named contacts set identity_v2=true. Put titles in priority order, custom titles first. Inspect research.title_research via lead_status. Pending research appears separately in the workbook. '+generator['description'])
            else:
                generator['inputSchema']['properties'].pop('identity_v2',None)
            if studio is not None and 'owner' in u['roles']:
                from .studio_model import Job
                schema=Job.model_json_schema();schema['properties']['mode']['enum']=(['research','benchmark'] if os.environ.get('KW_STUDIO_MCP_EXECUTE')=='1' else [])+(['web'] if os.environ.get('KW_STUDIO_MCP_WEB')=='1' else [])
                advertised.extend([
                    {'name':'studio_config','description':'List configured Research Studio model providers. Owner only.','inputSchema':{'type':'object','properties':{},'additionalProperties':False}},
                    {'name':'studio_runs','description':'List your recent company research assessments and benchmarks. Owner only.','inputSchema':{'type':'object','properties':{},'additionalProperties':False}},
                    {'name':'studio_run','description':'Run bounded company assessment, synthetic benchmark, or approved public company web research. Explicit owner intent required. For web, use provider public_web and limit 1–3; poll studio_runs. No automatic graph writes or contact research. Reuse exact request_key for retries.','inputSchema':schema}])
            if os.environ.get('KW_STUDIO_MCP_EXECUTE')!='1' and os.environ.get('KW_STUDIO_MCP_WEB')!='1':advertised=[t for t in advertised if t['name']!='studio_run']
            result={'tools':advertised}
        elif method=='tools/call':
            name=params.get('name');args=params.get('arguments',{})
            if not isinstance(args,dict):return rpc_error(ident,-32602,'Invalid tool arguments')
            try:
                if name in {'studio_config','studio_runs','studio_run'}:
                    if studio is None or 'owner' not in u['roles']:return rpc_error(ident,-32602,'Unknown tool')
                    if name=='studio_run':
                        from .studio_model import Job
                        job=Job.model_validate(args)
                        if job.mode=='adaptive_web':raise ValueError('Adaptive research requires owner Studio UI')
                        flag='KW_STUDIO_MCP_WEB' if job.mode=='web' else 'KW_STUDIO_MCP_EXECUTE'
                        if os.environ.get(flag)!='1':return rpc_error(ident,-32602,'Unknown tool')
                        data=studio[2](u,job,background)
                    else:
                        if args:return rpc_error(ident,-32602,'Unexpected arguments')
                        data=studio[0 if name=='studio_config' else 1](u)
                elif name=='generate_leads':
                    body=LeadRequest.model_validate(args)
                    rid=create(body,u)['id'];data=advance(rid,u)
                elif name=='list_lead_requests':
                    limit=args.get('limit',5)
                    if set(args)-{'limit'} or type(limit) is not int or not 1<=limit<=10:return rpc_error(ident,-32602,'Invalid request list limit')
                    data=list_requests(limit,u)
                elif name=='list_titles':
                    if args:return rpc_error(ident,-32602,'Unexpected arguments')
                    data=titles(u)
                else:
                    if name not in {'advance_leads','lead_status','reviewed_contacts','start_research','cancel_research'}:return rpc_error(ident,-32602,'Unknown tool')
                    allowed={'request_id','offset','limit'} if name=='reviewed_contacts' else {'request_id'}
                    if 'request_id' not in args or set(args)-allowed or not isinstance(args['request_id'],str) or not re.fullmatch(r'lead_request:[a-f0-9]{32}',args['request_id']):return rpc_error(ident,-32602,'Invalid request ID')
                    paged=name=='reviewed_contacts' and ('offset' in args or 'limit' in args)
                    if paged:
                        offset=args.get('offset',0);limit=args.get('limit',3)
                        if type(offset) is not int or not 0<=offset<=600 or type(limit) is not int or not 1<=limit<=5:return rpc_error(ident,-32602,'Invalid contact page')
                    fn={'advance_leads':advance,'lead_status':status,'reviewed_contacts':contacts,'start_research':research,'cancel_research':cancel}[name]
                    data=fn(args['request_id'],u)
                    if paged:
                        rows=data['items'];page=rows[offset:offset+limit]
                        data={**data,'items':page,'offset':offset,'total':len(rows),'next_offset':offset+len(page) if offset+len(page)<len(rows) else None}
                result={'content':[{'type':'text','text':json.dumps(data,ensure_ascii=False,default=str)}],'isError':False}
            except ValidationError:return rpc_error(ident,-32602,'Invalid lead request')
            except HTTPException as exc:
                # A refusal (4xx) carries KLI's own fixed, account-scoped reason
                # so the caller can act on it. Server errors stay generic.
                if 400<=exc.status_code<500 and isinstance(exc.detail,str) and exc.detail:
                    text_=f'Request refused ({exc.status_code}): {exc.detail}'
                else:
                    text_=f'Operation unavailable ({exc.status_code}). Check request ownership, permissions and worker configuration.'
                result={'content':[{'type':'text','text':text_}],'isError':True}
            except (ValueError,PermissionError,KeyError):
                result={'content':[{'type':'text','text':'Operation unavailable; request or approval could not be established.'}],'isError':True}
        else:return rpc_error(ident,-32601,'Method not found')
        return JSONResponse({'jsonrpc':'2.0','id':ident,'result':result})
    @app.post('/mcp')
    async def mcp(request:Request,background:BackgroundTasks,u=Depends(authenticate)):
        if not set(u['roles'])&{'owner','lead_user'}:raise HTTPException(403,'Forbidden')
        origin=request.headers.get('origin')
        if origin is not None and origin!=ORIGIN:raise HTTPException(403,'Invalid origin')
        if request.headers.get('content-type','').split(';')[0]!='application/json':raise HTTPException(415,'JSON required')
        protocol=request.headers.get('mcp-protocol-version')
        if protocol is not None and protocol not in VERSIONS:raise HTTPException(400,'Unsupported protocol version')
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>65536:raise HTTPException(413,'Request too large')
        try:message=json.loads(raw)
        except (ValueError,UnicodeError):return rpc_error(None,-32700,'Parse error')
        if not isinstance(message,dict) or message.get('jsonrpc')!='2.0' or not isinstance(message.get('method'),str) or not isinstance(message.get('params',{}),dict):
            return rpc_error(None,-32600,'Invalid request')
        if 'id' not in message:
            if message['method'] in {'notifications/initialized','notifications/cancelled'}:return Response(status_code=202)
            return rpc_error(None,-32600,'Unsupported notification')
        if type(message['id']) not in {str,int}:return rpc_error(None,-32600,'Invalid request ID')
        return await run_in_threadpool(dispatch,message,u,background)
