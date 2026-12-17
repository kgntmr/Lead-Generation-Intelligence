"""Explicit company-only CRO snapshot acquisition. No contacts or purchases."""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import argparse, hashlib, json, os, re, tempfile, time, zipfile
from .acquisition import checked_url, public_ips, PinnedHTTPS
from .ingestion import import_cro, import_filings
from .store import Store

BASE = 'https://opendata.cro.ie'
DATASETS = {
    'companies': ('bf6f837d-0946-4c14-9a99-82cd6980c121', '3fef41bc-b8f4-4b10-8434-ce51c29b1bba', 'companies.csv.zip'),
    'filings_2024': ('99e64d94-0a2f-4cd1-b237-7164bec1426e', '4dc79788-845b-4373-aaf9-77be6feb049b', 'financial_statements_2024.csv'),
}
MAX_COMPRESSED = 150_000_000
MAX_EXPANDED = 500_000_000

@dataclass(frozen=True)
class Approval:
    dataset: str
    resource_url: str
    approved_by: str
    expires_at: str
    licence: str = 'CC-BY-4.0'
    purpose: str = 'company-only research'

    def validate(self):
        if self.dataset not in DATASETS or not self.approved_by.strip() or self.licence != 'CC-BY-4.0' or self.purpose != 'company-only research':
            raise PermissionError('Missing source approval')
        expires = datetime.fromisoformat(self.expires_at)
        if expires.tzinfo is None or expires <= datetime.now(timezone.utc):
            raise PermissionError('Approval expired')
        pkg, resource, filename = DATASETS[self.dataset]
        parsed = checked_url(self.resource_url)
        if parsed.hostname != 'opendata.cro.ie' or parsed.query or parsed.path != f'/dataset/{pkg}/resource/{resource}/download/{filename}':
            raise PermissionError('Unapproved CRO resource')
        return pkg, resource

def check_catalogue(raw, approval):
    pkg, resource = approval.validate()
    data = json.loads(raw)
    if data.get('success') is not True:
        raise ValueError('CRO catalogue failure')
    result = data['result']
    if result['id'] != pkg or result.get('license_id') != approval.licence:
        raise PermissionError('Catalogue identity/licence changed')
    matches = [r for r in result['resources'] if r['id'] == resource and r.get('state') == 'active']
    if len(matches) != 1 or matches[0]['url'] != approval.resource_url:
        raise PermissionError('CRO resource changed; review required')
    return matches[0]

# CRO serves bulk files from its public object-storage bucket via a signed,
# short-lived 302. Exactly one redirect is followed, only for an approved
# resource download, only to this bucket and the same resource id.
BULK_HOST = re.compile(r'[a-z]{2}-[a-z]{3}-[0-9]\.linodeobjects\.com')
BULK_PREFIX = '/cro-bulk-store-public/dataset/resources/'
REDIRECTS = {301, 302, 303, 307, 308}

def bulk_redirect(location, approval):
    """Return the parsed bulk-store URL a CRO redirect may lead to, or refuse."""
    if approval is None or not location:
        raise PermissionError('CRO redirect not allowed')
    target = checked_url(location)
    _, resource = approval.validate()
    if not BULK_HOST.fullmatch(target.hostname or '') or not target.path.startswith(BULK_PREFIX + resource + '/'):
        raise PermissionError('CRO redirect target not allowed')
    if target.path.rsplit('/', 1)[-1] != DATASETS[approval.dataset][2]:
        raise PermissionError('CRO redirect file not allowed')
    return target

def download(url, output, cap, *, resolver=None, connection=PinnedHTTPS, approval=None, deadline=180):
    p = checked_url(url)
    if p.hostname != 'opendata.cro.ie':
        raise PermissionError('Unexpected CRO host')
    if approval is not None:
        approval.validate()
    started = time.monotonic(); h = hashlib.sha256(); size = 0
    for hop in range(2):
        ips = public_ips(p.hostname, resolver) if resolver else public_ips(p.hostname)
        client = connection(p.hostname, ips[0])
        try:
            client.request('GET', p.path + ('?' + p.query if p.query else ''), headers={'User-Agent':'KomodoWorks-Research/0.3','Accept-Encoding':'identity'})
            response = client.getresponse()
            if response.status in REDIRECTS and hop == 0 and url == getattr(approval, 'resource_url', None):
                p = bulk_redirect(response.getheader('Location'), approval)
                continue
            if response.status != 200:
                raise PermissionError(f'CRO response not allowed (HTTP {response.status})')
            if response.getheader('Content-Encoding','identity').lower() != 'identity':
                raise PermissionError('CRO response not allowed (unsupported content encoding)')
            length = response.getheader('Content-Length')
            if length and int(length) > cap:
                raise ValueError('Response too large')
            while True:
                if time.monotonic() - started > deadline:
                    raise TimeoutError('Download deadline')
                block = response.read(64 * 1024)
                if not block:
                    break
                size += len(block)
                if size > cap:
                    raise ValueError('Response too large')
                h.update(block); output.write(block)
            if not size or (length and size != int(length)):
                raise ValueError('Incomplete response')
            return {'sha256':h.hexdigest(),'bytes':size,'etag':response.getheader('ETag'),'last_modified':response.getheader('Last-Modified')}
        finally:
            client.close()
    raise PermissionError('CRO redirect not allowed')

def validate_file(path, dataset):
    if dataset == 'companies':
        with zipfile.ZipFile(path) as z:
            entries = z.infolist()
            if len(entries) != 1 or entries[0].filename != 'companies.csv' or entries[0].file_size > MAX_EXPANDED or entries[0].flag_bits & 1:
                raise ValueError('Unexpected or unsafe ZIP')
    else:
        with open(path,'rb') as f:
            if b'company_num' not in f.readline(4096):
                raise ValueError('Unexpected filings file')

def acquire(store, approval, root, *, enabled=False, downloader=download):
    if not enabled:
        raise PermissionError('Live source activation required')
    pkg, resource = approval.validate()
    root = Path(root); root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise PermissionError('Private snapshot directory required')
    with tempfile.TemporaryFile() as metadata:
        receipt = downloader(BASE+'/api/3/action/package_show?id='+pkg,metadata,2_000_000,approval=approval)
        metadata.seek(0); check_catalogue(metadata.read(),approval)
    with tempfile.NamedTemporaryFile(dir=root,delete=False) as out:
        path = Path(out.name)
        try:
            raw_receipt = downloader(approval.resource_url,out,MAX_COMPRESSED,approval=approval)
            out.flush(); os.fsync(out.fileno())
            approval.validate(); validate_file(path,approval.dataset)
            # Verify content hash independently of the downloader.
            with path.open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest() != raw_receipt['sha256']:
                    raise ValueError('Snapshot hash mismatch')
            final = root/(raw_receipt['sha256']+('-companies.zip' if approval.dataset=='companies' else '-filings.csv'))
            os.replace(path,final)
        finally:
            path.unlink(missing_ok=True)
    receipt = {'dataset':approval.dataset,'resource_id':resource,'licence':approval.licence,'attribution':'Contains Irish Public Sector Data licensed under CC BY 4.0','retrieved_at':datetime.now(timezone.utc).isoformat(),'catalogue_sha256':receipt['sha256'],**raw_receipt}
    receipt_path=root/(raw_receipt['sha256']+'-receipt.json')
    fd=os.open(receipt_path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as f:json.dump(receipt,f)
    approval.validate()
    imported = import_cro(store,final,identity_evidence=True) if approval.dataset=='companies' else import_filings(store,final)
    return {'receipt':receipt,'import':imported}

def environment_approvals(dataset=None):
    """Load exact owner-approved manifests; company seed is independent of filings."""
    selected=(dataset,) if dataset else tuple(DATASETS)
    result=[]
    for name in selected:
        if name not in DATASETS:raise ValueError('Unknown CRO dataset')
        approval=Approval(**json.loads(os.environ['KW_CRO_'+name.split('_')[0].upper()+'_APPROVAL']))
        if approval.dataset!=name:raise PermissionError('CRO environment approval dataset mismatch')
        approval.validate()
        result.append(approval)
    return result

def main():
    parser=argparse.ArgumentParser()
    selection=parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--approval',type=Path)
    selection.add_argument('--from-env',action='store_true')
    parser.add_argument('--dataset',choices=tuple(DATASETS),help='Select one approved dataset from the environment')
    parser.add_argument('--private-root',required=True,type=Path)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--refresh',action='store_true',help='Scheduled daily refresh: skip if imported within 20h; then re-import approved recognition lists')
    args=parser.parse_args()
    if not args.live:raise PermissionError('Explicit live source activation required')
    if args.dataset and not args.from_env:parser.error('--dataset requires --from-env')
    approvals=environment_approvals(args.dataset) if args.from_env else [Approval(**json.loads(args.approval.read_text()))]
    for a in approvals:a.validate()
    store=Store(create_schema=False)
    if not args.refresh:
        for a in approvals:print(json.dumps(acquire(store,a,args.private_root,enabled=True)))
        return
    raise SystemExit(scheduled_refresh(store,approvals,args.private_root))


REFRESH_LOCK=0x4B4C4943  # One registry refresh at a time across all replicas.


class RefreshLock:
    """Single-run guard. PostgreSQL advisory lock; file lock for local stores."""
    def __init__(self,store,root):
        self.store,self.root,self.held=store,Path(root),None

    def __enter__(self):
        if self.store.engine.dialect.name=='postgresql':
            from sqlalchemy import text
            conn=self.store.engine.connect()
            if conn.execute(text('SELECT pg_try_advisory_lock(:k)'),{'k':REFRESH_LOCK}).scalar():
                self.held=('pg',conn);return True
            conn.close();return False
        import fcntl
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd=os.open(self.root/'.refresh.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd);return False
        self.held=('file',fd);return True

    def __exit__(self,*exc):
        if self.held is None:return False
        kind,handle=self.held
        if kind=='pg':
            from sqlalchemy import text
            handle.execute(text('SELECT pg_advisory_unlock(:k)'),{'k':REFRESH_LOCK});handle.close()
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_UN);os.close(handle)
        self.held=None;return False


def scheduled_refresh(store,approvals,root,*,acquire_fn=None,emit=print):
    """Scheduled companies refresh. Returns a process exit status.

    A concurrent run exits without work. A failure keeps the last usable
    snapshot (acquire validates before replacing it) and emits one structured
    alert line with a non-zero status for the scheduler to surface.
    """
    acquire_fn=acquire_fn or acquire
    with RefreshLock(store,root) as locked:
        if not locked:
            emit(json.dumps({'refresh':'skipped_concurrent_run'}));return 0
        if not refresh_due(store):
            emit(json.dumps({'refresh':'skipped_recent_import'}));return 0
        try:
            for a in approvals:emit(json.dumps(acquire_fn(store,a,root,enabled=True)))
            from .site_resolution import Approval as SiteApproval,import_recognition
            site=SiteApproval.from_env()
            if site is not None and site.recognition_lists:emit(json.dumps({'recognition':import_recognition(store,site)}))
        except Exception as exc:  # Alert, never partial success.
            emit(json.dumps({'refresh':'failed','alert':True,'error':type(exc).__name__,
                             'at':datetime.now(timezone.utc).isoformat()}))
            return 1
    emit(json.dumps({'refresh':'completed'}))
    return 0

def refresh_due(store,hours=20):
    """A1 daily refresh is idempotent: an unchanged snapshot replays, and a
    run imported within the window is not re-downloaded."""
    from datetime import timedelta
    from sqlalchemy import select
    from .store import runs
    from .production_store import aware,utcnow
    with store.engine.connect() as c:
        latest=c.execute(select(runs.c.finished_at,runs.c.result_json)
            .where(runs.c.source_id=='S01')
            .order_by(runs.c.finished_at.desc(),runs.c.snapshot_id.desc()).limit(1)).first()
    if latest is None:
        return True
    last,result_json=latest
    # Refresh immediately after upgrading from the legacy import format.
    # acquire() backfills the immutable snapshot idempotently; subsequent
    # runs retain the normal refresh interval.
    if json.loads(result_json).get('site_identity_v2') is not True:
        return True
    return aware(datetime.fromisoformat(last) if isinstance(last,str) else last)+timedelta(hours=hours)<=utcnow()
if __name__=='__main__':main()
