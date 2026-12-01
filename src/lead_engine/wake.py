"""Fixed private-network wake target, signed finite request commands."""
import hashlib,hmac,os,time,re
import httpx
WORKER='http://lead-contact-worker.railway.internal:8000'
def configured():
    return bool(os.environ.get('KW_RESEARCH_WAKE_SECRET'))
def signature(secret,action,request_id,stamp):
    if len(secret)<32:raise ValueError('Strong private wake secret required')
    if action not in {'run','cancel'} or not re.fullmatch(r'lead_request:[a-f0-9]{32}',request_id):raise ValueError('Invalid wake command')
    return hmac.new(secret.encode(),f'{action}\n{request_id}\n{stamp}'.encode(),hashlib.sha256).hexdigest()
def dispatch(request_id,action='run',client=None):
    secret=os.environ['KW_RESEARCH_WAKE_SECRET'];stamp=int(time.time())
    headers={'X-KW-Wake-Timestamp':str(stamp),'X-KW-Wake-Signature':signature(secret,action,request_id,stamp)}
    if client:
        r=client.post(WORKER+'/internal/'+action,json={'request_id':request_id},headers=headers)
    else:
        with httpx.Client(timeout=8,follow_redirects=False,trust_env=False) as http:r=http.post(WORKER+'/internal/'+action,json={'request_id':request_id},headers=headers)
    if r.status_code!=202:raise RuntimeError('Worker wake unavailable')
    return True
def authorised(secret,action,request_id,stamp,provided):
    try:
        if abs(int(time.time())-int(stamp))>60:return False
        return hmac.compare_digest(signature(secret,action,request_id,int(stamp)),provided)
    except (ValueError,TypeError):return False
