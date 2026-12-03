"""Offline release-image application smoke test, no production credentials."""
import os,subprocess,sys,time
from datetime import datetime,timezone,timedelta
from pathlib import Path
import tempfile
import httpx,jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

def main():
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        public=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        env={**os.environ,'KW_DATABASE_URL':'sqlite:///'+str(Path(tmp)/'smoke.db'),
             'KW_OIDC_ISSUER':'https://synthetic.example.org','KW_OIDC_AUDIENCE':'image-smoke',
             'KW_OIDC_PUBLIC_KEY':public,'KW_MCP_ENABLED':'1'}
        env.pop('KW_REQUIRE_PRODUCTION_AUTH',None)
        subprocess.run([sys.executable,'-m','alembic','upgrade','head'],env=env,check=True)
        server=subprocess.Popen([sys.executable,'-m','uvicorn','lead_engine.api:create_app','--factory','--host','127.0.0.1','--port','8765','--no-access-log'],env=env)
        try:
            with httpx.Client(base_url='http://127.0.0.1:8765',timeout=3,trust_env=False) as client:
                for _ in range(50):
                    if server.poll() is not None:raise RuntimeError('Application startup failed')
                    try:
                        if client.get('/health').status_code==200:break
                    except httpx.TransportError:pass
                    time.sleep(.2)
                else:raise RuntimeError('Application startup timed out')
                assert client.get('/ready').status_code==200
                assert client.get('/v1/accounts').status_code==401
                now=datetime.now(timezone.utc)
                token=jwt.encode({'sub':'image-smoke-owner','iss':env['KW_OIDC_ISSUER'],'aud':env['KW_OIDC_AUDIENCE'],'iat':now,'exp':now+timedelta(minutes=3),'roles':['owner']},key,algorithm='RS256')
                headers={'Authorization':'Bearer '+token}
                assert client.get('/v1/accounts',headers=headers).status_code==200
                assert client.post('/mcp',headers=headers,json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).status_code==200
                request=client.post('/v1/lead-requests',headers=headers,json={'request_key':'image-smoke-001','count':1})
                assert request.status_code==202
                rid=request.json()['id']
                assert client.post('/v1/lead-requests/'+rid+'/advance',headers=headers).json()['state']=='completed'
                print('Release image migrations, application startup, health, auth, MCP and request lifecycle passed.')
        finally:
            server.terminate()
            try:server.wait(5)
            except subprocess.TimeoutExpired:server.kill();server.wait()
if __name__=='__main__':main()
