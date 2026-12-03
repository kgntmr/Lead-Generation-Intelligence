"""Offline owner-operated suppression export and isolated restore reconciliation.

Canonical pseudonymous IDs and timestamps only. This is not full erasure.
"""
import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from sqlalchemy import select
from .store import entities,suppressions

IDENT=re.compile(r'([a-z_]{1,40}):[a-f0-9]{32}\Z')
MAX_BYTES=16_000_000


def validate(data):
    if not isinstance(data,dict) or data.get('schema_version')!=1 or not isinstance(data.get('entries'),list):raise ValueError('Invalid suppression ledger')
    result={}
    for row in data['entries']:
        if not isinstance(row,dict) or set(row)!={'entity_id','at'}:raise ValueError('Unexpected fields')
        ident=row['entity_id']
        if not isinstance(ident,str) or not IDENT.fullmatch(ident) or ident in result:raise ValueError('Invalid suppression identifier')
        stamp=datetime.fromisoformat(row['at'])
        if stamp.tzinfo is None:raise ValueError('Timezone required')
        result[ident]=stamp
    return result


def read_ledger(path,expected):
    if not isinstance(expected,str) or not re.fullmatch(r'[a-f0-9]{64}',expected):raise ValueError('Trusted ledger hash required')
    with Path(path).open('rb') as stream:raw=stream.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES or hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('Suppression ledger hash mismatch')
    return validate(json.loads(raw))


def export(store,output,*,previous=None,previous_sha=None):
    path=Path(output)
    if path.exists():raise FileExistsError('Refusing to overwrite an existing ledger')
    if bool(previous)!=bool(previous_sha):raise ValueError('Prior ledger and hash required together')
    entries=read_ledger(previous,previous_sha) if previous else {}
    with store.engine.connect() as c:
        for row in c.execute(select(suppressions.c.entity_id,suppressions.c.at)).mappings():
            for ident,stamp in validate({'schema_version':1,'entries':[dict(row)]}).items():
                entries[ident]=min(entries.get(ident,stamp),stamp)
    payload=json.dumps({'schema_version':1,'entries':[{'entity_id':i,'at':s.isoformat()} for i,s in sorted(entries.items())]},sort_keys=True,separators=(',',':')).encode()
    if len(payload)>MAX_BYTES:raise ValueError('Suppression ledger size limit')
    fd,tmp=tempfile.mkstemp(prefix='.kw-suppression-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(payload);stream.flush();os.fsync(stream.fileno())
        os.link(tmp,path)
        directory=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:os.unlink(tmp)
    return {'entries':len(entries),'sha256':hashlib.sha256(payload).hexdigest()}


def replay(store,path,expected,*,confirm_isolated=False):
    if confirm_isolated is not True:raise PermissionError('Explicit isolated restore confirmation required')
    entries=read_ledger(path,expected)
    created=0
    with store.engine.begin() as c:
        for ident,stamp in entries.items():
            if c.execute(select(entities.c.id).where(entities.c.id==ident)).first() is None:
                # The identity may have been created after the backup.
                store.put(c,entities,dict(id=ident,kind=IDENT.fullmatch(ident)[1],
                    label='Suppressed entity',native_id=None,name_key=''))
                created+=1
            store.put(c,suppressions,dict(entity_id=ident,reason='restore_ledger',at=stamp.isoformat()))
            if not store.blocked(c,ident):raise RuntimeError('Suppression replay incomplete')
    return {'entries':len(entries),'placeholder_entities':created,'verified':True}


def main():
    from .store import Store
    p=argparse.ArgumentParser(description='Offline suppression ledger maintenance')
    sub=p.add_subparsers(dest='command',required=True)
    e=sub.add_parser('export');e.add_argument('output');e.add_argument('--previous');e.add_argument('--previous-sha')
    r=sub.add_parser('replay');r.add_argument('ledger');r.add_argument('--sha256',required=True)
    r.add_argument('--confirm-isolated-restore',action='store_true')
    a=p.parse_args()
    if a.command=='replay' and not a.confirm_isolated_restore:raise PermissionError('Explicit isolated restore confirmation required')
    store=Store(os.environ['KW_SUPPRESSION_MAINTENANCE_DATABASE_URL'],create_schema=False)
    try:
        result=export(store,a.output,previous=a.previous,previous_sha=a.previous_sha) if a.command=='export' else replay(store,a.ledger,a.sha256,confirm_isolated=a.confirm_isolated_restore)
        print(json.dumps(result,sort_keys=True))
    finally:store.engine.dispose()


if __name__=='__main__':main()
