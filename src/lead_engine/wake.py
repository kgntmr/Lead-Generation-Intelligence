"""Fixed private-network wake target, signed finite request commands."""
import hashlib,hmac,os,time,re,secrets
from datetime import datetime,timezone
from sqlalchemy import Table,Column,String,DateTime,delete
from .store import m,key
from .production_store import insert_once,utcnow
import httpx
WORKER='http://lead-contact-worker.railway.internal:8000'
def configured():
    return bool(os.environ.get('KW_RESEARCH_WAKE_SECRET'))
commands=Table('worker_command_receipts',m,
    Column('id',String(80),primary_key=True),Column('expires_at',DateTime(timezone=True),nullable=False,index=True))

def signature(secret,action,request_id,stamp,command_id=None):
    if len(secret)<32:raise ValueError('Strong private wake secret required')
    if action not in {'run','cancel'} or not re.fullmatch(r'lead_request:[a-f0-9]{32}',request_id):raise ValueError('Invalid wake command')
    if command_id is not None and not re.fullmatch(r'[a-f0-9]{32}',command_id):raise ValueError('Invalid command ID')
    message=f'{action}\n{request_id}\n{stamp}'+('\n'+command_id if command_id is not None else '')
    return hmac.new(secret.encode(),message.encode(),hashlib.sha256).hexdigest()
def dispatch(request_id,action='run',client=None):
    secret=os.environ['KW_RESEARCH_WAKE_SECRET'];stamp=int(time.time())
    command_id=secrets.token_hex(16)
    headers={'X-KW-Wake-Timestamp':str(stamp),'X-KW-Wake-Command':command_id,'X-KW-Wake-Signature':signature(secret,action,request_id,stamp,command_id)}
    if client:
        r=client.post(WORKER+'/internal/'+action,json={'request_id':request_id},headers=headers)
    else:
        with httpx.Client(timeout=8,follow_redirects=False,trust_env=False) as http:r=http.post(WORKER+'/internal/'+action,json={'request_id':request_id},headers=headers)
    if r.status_code!=202:raise RuntimeError('Worker wake unavailable')
    return True
def authorised(secret,action,request_id,stamp,provided,command_id=None):
    try:
        if abs(int(time.time())-int(stamp))>60:return False
        return hmac.compare_digest(signature(secret,action,request_id,int(stamp),command_id),provided)
    except (ValueError,TypeError):return False


def consume(store,secret,action,request_id,stamp,provided,command_id=None):
    """Atomic one-use command receipt, across processes and restarts.
    
    Signature checking alone is deliberately side-effect free. Legacy signed
    commands retain compatibility but their MAC can be consumed only once.
    """
    if not authorised(secret,action,request_id,stamp,provided,command_id):return False
    ident=key('wake_command',[command_id if command_id is not None else provided])
    expires=datetime.fromtimestamp(int(stamp)+61,timezone.utc)
    with store.engine.begin() as c:
        c.execute(delete(commands).where(commands.c.expires_at<=utcnow()))
        if not authorised(secret,action,request_id,stamp,provided,command_id):return False
        return insert_once(c,commands,dict(id=ident,expires_at=expires))
