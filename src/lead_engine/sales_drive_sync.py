"""Private Drive pull transport. No inbound port, no public API, dry-run by default."""
import io
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import zipfile

from .sales_drive_bundle import MAX_BYTES, NAME, sha, validate_bundle

FOLDER_ID=re.compile(r'[A-Za-z0-9_-]{10,150}\Z')
TOKEN_URL='https://oauth2.googleapis.com/token'
API='https://www.googleapis.com/drive/v3'
PROBE_SHA='8564e68dee7e63d603696f47272dbbe6e449d58612a128120d2183cda9a9d937'

class SyncStageError(Exception):
    """Fixed stage identifiers and safe exception class/status only."""
    def __init__(self, stage, cause):
        self.stage=stage
        self.kind=type(cause).__name__
        response=getattr(cause,'response',None)
        status=getattr(response,'status_code',None)
        self.status=status if type(status) is int and 100<=status<=599 else None

@contextmanager
def stage(name):
    try:
        yield
    except SyncStageError:
        raise
    except Exception as exc:
        raise SyncStageError(name,exc) from None

def token(client, config):
    with stage('service_account_signing'):
        import jwt
        now=int(time.time())
        assertion=jwt.encode({'iss':config['client_email'],'scope':'https://www.googleapis.com/auth/drive.readonly',
                              'aud':TOKEN_URL,'iat':now,'exp':now+300},config['private_key'],algorithm='RS256')
    with stage('google_oauth_token'):
        r=client.post(TOKEN_URL,data={'grant_type':'urn:ietf:params:oauth:grant-type:jwt-bearer','assertion':assertion})
        r.raise_for_status()
        return r.json()['access_token']

def files(client,folder,headers):
    if not FOLDER_ID.fullmatch(folder):raise ValueError('Invalid folder')
    page=None;seen=set();rows=[]
    for _ in range(100):
        p={'q':f"'{folder}' in parents and trashed = false",'fields':'nextPageToken,files(id,name,size,sha256Checksum,parents,mimeType)','pageSize':100}
        if page:p['pageToken']=page
        r=client.get(API+'/files',params=p,headers=headers)
        r.raise_for_status(); result=r.json()
        for row in result['files']:
            if folder not in row.get('parents',[]) or row['id'] in seen or not FOLDER_ID.fullmatch(row['id']):
                raise ValueError('Ambiguous folder listing')
            seen.add(row['id']);rows.append(row)
        page=result.get('nextPageToken')
        if not page:return rows
    raise ValueError('Folder pagination limit')

def download(client,row,headers,limit=MAX_BYTES):
    size=int(row['size'])
    if not 0<size<=limit:raise ValueError('File limit')
    body=io.BytesIO()
    with client.stream('GET',API+'/files/'+row['id'],params={'alt':'media'},headers=headers) as r:
        r.raise_for_status()
        for chunk in r.iter_bytes():
            if body.tell()+len(chunk)>size:raise ValueError('File size mismatch')
            body.write(chunk)
    data=body.getvalue()
    if len(data)!=size or sha(data)!=row.get('sha256Checksum'):raise ValueError('Drive checksum mismatch')
    return data

def latest(rows,pattern=NAME):
    matches=[]
    for row in rows:
        m=pattern.fullmatch(row['name'])
        if m:matches.append((int(m[1]),row))
    if not matches:return None
    v=max(x[0] for x in matches)
    candidates=[r for n,r in matches if n==v]
    if len({r['name'] for r in candidates})!=1:raise ValueError('Conflicting newest transfer')
    # Identical immutable transfer filenames can appear after retries.
    if len({(r.get('sha256Checksum'),r.get('size')) for r in candidates})!=1:raise ValueError('Conflicting duplicate transfer')
    return sorted(candidates,key=lambda r:r['id'])[0]

def run():
    with stage('configuration'):
        import httpx
        config=json.loads(os.environ['KLI_DRIVE_SERVICE_ACCOUNT_JSON'])
        folder=os.environ['KLI_DRIVE_FOLDER_ID']
        if not isinstance(config,dict) or config.get('type')!='service_account':
            raise ValueError('Expected service account JSON')
    with httpx.Client(timeout=30,follow_redirects=False,trust_env=False) as client:
        headers={'Authorization':'Bearer '+token(client,config)}
        with stage('drive_list'):
            rows=files(client,folder,headers)
        if os.environ.get('KLI_DRIVE_PROBE_ONLY','1')=='1':
            with stage('probe_selection'):
                probes=[r for r in rows if r['name']=='kli-transfer-test.json']
                if len(probes)!=1:raise ValueError('Expected one probe')
            with stage('probe_download'):
                probe=download(client,probes[0],headers,4096)
            with stage('probe_checksum'):
                if sha(probe)!=PROBE_SHA:raise ValueError('Connection probe mismatch')
            return {'state':'drive_probe_verified'}
        full=os.environ.get('KLI_DRIVE_FULL_GRAPH_REQUIRED')=='1'
        graph_snapshot=None
        if full:
            from .market_research_import import NAME as full_name,parse
            from .sales_drive_bundle import compact
            with stage('full_graph_transfer'):
                row=latest(rows,full_name)
                if row is None:return {'state':'no_full_graph_transfer'}
                compact_row=latest(rows)
                full_match=full_name.fullmatch(row['name'])
                if compact_row:
                    old=NAME.fullmatch(compact_row['name'])
                    if int(old[1])>int(full_match[1]) or (old[1]==full_match[1] and old[2]!=full_match[2]):raise ValueError('Graph/sales transfer version conflict')
                graph_snapshot=parse(row['name'],download(client,row,headers))
                version=graph_snapshot['version'];original_sha=graph_snapshot['digest']
                _,data=compact(graph_snapshot['archive'],version)
        else:
            row=latest(rows)
            if row is None:return {'state':'no_transfer'}
            data=download(client,row,headers)
            version,original_sha=validate_bundle(row['name'],data)
        from .sales_import import portable, apply
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'projection.zip';path.write_bytes(data)
            transfer_sha,a,p,blocked=portable(path)
            result={'state':'dry_run','version':version,'library_sha256':original_sha,'transfer_sha256':transfer_sha,
                    'accounts':len(a),'contact_channels':len(p),'graph_suppressions':len(blocked)}
            if graph_snapshot is not None:result['graph_counts']=graph_snapshot['counts']
            verify_only=os.environ.get('KLI_DRIVE_DB_VERIFY_ONLY')=='1'
            if os.environ.get('KLI_DRIVE_APPLY_ENABLED')!='1' and not verify_only:return result
            if os.environ.get('KW_SALES_IMPORT_APPROVED')!='1':raise ValueError('Import not approved')
            # The owner explicitly confirmed these are the complete authoritative feeds.
            # The portable graph supplies its own suppression rows; apply reads live
            # KLI suppressions and sales blocks inside the locked transaction.
            if os.environ.get('KLI_DRIVE_SUPPRESSION_SCOPE')!='graph+railway_kli+sales_blocks':
                raise ValueError('Complete suppression scope not configured')
            from .store import Store
            store=Store(os.environ['KLI_DRIVE_IMPORT_DATABASE_URL'],create_schema=False)
            if store.engine.dialect.name!='postgresql':raise ValueError('Private PostgreSQL required')
            with stage('restricted_role_check'):
                from sqlalchemy import text
                with store.engine.connect() as c:
                    checks=c.execute(text("""SELECT current_user='kw_sales_import_login',
                        NOT (SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls FROM pg_roles WHERE rolname=current_user),
                        NOT has_table_privilege(current_user,'public.sales_members','INSERT'),
                        NOT has_table_privilege(current_user,'public.suppressions','UPDATE'),
                        NOT has_column_privilege(current_user,'public.sales_accounts','assignee','UPDATE'),
                        NOT has_table_privilege(current_user,'public.claims','SELECT'),
                        has_function_privilege(current_user,'public.kw_sales_import_live_blocks()','EXECUTE')""")).one()
                    if not all(checks):raise ValueError('Restricted role checks failed')
            if verify_only:
                # Run the real import against live permissions and constraints, but roll
                # back every write. No copied production data or synthetic contacts.
                engine=store.engine
                class RollbackEngine:
                    @contextmanager
                    def begin(self):
                        with engine.connect() as c:
                            tx=c.begin()
                            try:
                                c.exec_driver_sql("SET LOCAL lock_timeout='5s'")
                                c.exec_driver_sql("SET LOCAL statement_timeout='30s'")
                                yield c
                            finally:tx.rollback()
                store.engine=RollbackEngine()
                try:
                    with stage('rollback_import_verification'):
                        outcome=apply(store,version,original_sha,a,p,blocked,reconcile_live=True,graph_snapshot=graph_snapshot)
                finally:store.engine=engine
                return {**result, 'state':'postgres_rollback_verified','verified_counts':outcome}
            # Bind the original graph digest to the import receipt; transfer digest is independently validated above.
            with stage('database_import'):
                outcome=apply(store,version,original_sha,a,p,blocked,reconcile_live=True,graph_snapshot=graph_snapshot)
            from sqlalchemy import select
            from .sales_store import imports
            with store.engine.connect() as c:
                receipt=c.execute(select(imports).where(imports.c.version==version)).mappings().one()
            if receipt['digest']!=original_sha:raise ValueError('Receipt mismatch')
            if graph_snapshot is not None:
                from .market_research_store import versions
                with store.engine.connect() as c:
                    graph_receipt=c.execute(select(versions).where(versions.c.version==version)).mappings().one()
                if graph_receipt['digest']!=original_sha or json.loads(graph_receipt['counts_json'])!=graph_snapshot['counts']:raise ValueError('Graph receipt mismatch')
            return {**result,**outcome,'receipt_counts':json.loads(receipt['counts_json'])}

def main():
    try:print(json.dumps(run(),sort_keys=True))
    except SyncStageError as exc:
        print(json.dumps({'state':'blocked','stage':exc.stage,'error_kind':exc.kind,'http_status':exc.status},sort_keys=True),file=sys.stderr)
        raise SystemExit(1) from None
    except Exception:
        # Never log inputs, source references, OAuth responses, credentials or contact data.
        print('KLI Drive sync blocked; check connection, version, checksum, suppression and import approval',file=sys.stderr)
        raise SystemExit(1) from None

if __name__=='__main__':main()
