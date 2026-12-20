"""Private, deterministic, minimal transport for the existing sales importer.

The original Library graph never enters Drive. No predictions, journals,
relationship rows, source bodies or non-import metadata are copied.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import zipfile

MAX_BYTES = 128 * 1024 * 1024
PREDICATES = frozenset({
    'listed_mobile','reported_work_email','direct_office_phone','candidate_role',
    'office_phone','general_inbox','department_phone','activity','location',
    'employee_count','revenue','website','technology_intelligence',
})
CLASSIFICATION = ('industries','subindustry','employees','revenue_eur','checked','sources')
NAME = re.compile(r'kli-sales-v([1-9][0-9]{0,9})-([0-9a-f]{64})-([0-9a-f]{64})\.zip\Z')

def sha(data):
    return hashlib.sha256(data).hexdigest()

def compact(source, version):
    if type(version) is not int or not 0 < version < 10**10:
        raise ValueError('Invalid Library version')
    if len(source)>MAX_BYTES:
        raise ValueError('Archive limit')
    with zipfile.ZipFile(io.BytesIO(source)) as z:
        names=z.namelist()
        if len(set(names))!=len(names) or not {'market.sqlite','SHA256'}<=set(names) or set(names)-{'market.sqlite','SHA256','runs.json'} or sum(i.file_size for i in z.infolist())>MAX_BYTES:
            raise ValueError('Invalid archive')
        data=z.read('market.sqlite')
        if sha(data)!=z.read('SHA256').decode().strip():raise ValueError('Checksum mismatch')
    src=sqlite3.connect(':memory:')
    dst=sqlite3.connect(':memory:')
    try:
        src.deserialize(data)
        src.execute('PRAGMA trusted_schema=OFF')
        src.execute('PRAGMA query_only=ON')
        if src.execute('PRAGMA application_id').fetchone()!=(0x4B4C4931,) or src.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or src.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Invalid graph')
        dst.executescript("""
        PRAGMA application_id=1263290673;
        CREATE TABLE entities(id TEXT PRIMARY KEY,kind TEXT NOT NULL,label TEXT NOT NULL);
        CREATE TABLE claims(id TEXT PRIMARY KEY,subject_id TEXT NOT NULL,object_id TEXT,predicate TEXT NOT NULL,value_json TEXT NOT NULL,locator TEXT,status TEXT);
        CREATE TABLE suppressions(entity_id TEXT PRIMARY KEY);
        CREATE TABLE market_segments(company TEXT,revision INTEGER,data TEXT,PRIMARY KEY(company,revision));
        """)
        dst.executemany('INSERT INTO entities VALUES (?,?,?)',src.execute("SELECT id,kind,label FROM entities WHERE kind IN ('research_company','research_person') ORDER BY id"))
        dst.executemany('INSERT INTO suppressions VALUES (?)',src.execute('SELECT entity_id FROM suppressions ORDER BY entity_id'))
        for row in src.execute('SELECT id,subject_id,object_id,predicate,value_json,locator,status FROM claims ORDER BY id'):
            if row[3] not in PREDICATES or row[-1] not in ('accepted','observed','pending'):continue
            val=json.loads(row[4])
            if not isinstance(val,dict):continue
            # Generic employer channels are used for exclusion even without observed scope.
            if row[3] not in ('office_phone','general_inbox','department_phone') and val.get('basis') not in ('observed','corroborated'):continue
            dst.execute('INSERT INTO claims VALUES (?,?,?,?,?,?,?)',row)
        for company,revision,raw in src.execute('SELECT company,revision,data FROM market_segments ORDER BY company,revision'):
            val=json.loads(raw)
            dst.execute('INSERT INTO market_segments VALUES (?,?,?)',(company,revision,json.dumps({k:val[k] for k in CLASSIFICATION if k in val},sort_keys=True,ensure_ascii=False)))
        dst.commit()
        reduced=dst.serialize()
    finally:
        src.close();dst.close()
    original_sha=sha(source)
    manifest={'format':'kli-sales-transfer-v1','library_version':version,'library_sha256':original_sha}
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for name,body in [('market.sqlite',reduced),('SHA256',sha(reduced)),('runs.json',json.dumps(manifest,sort_keys=True))]:
            z.writestr(zipfile.ZipInfo(name),body,compress_type=zipfile.ZIP_DEFLATED)
    payload=out.getvalue()
    return f'kli-sales-v{version}-{original_sha}-{sha(payload)}.zip',payload

def validate_bundle(name,payload):
    match=NAME.fullmatch(name)
    if not match or len(payload)>MAX_BYTES or sha(payload)!=match[3]:
        raise ValueError('Transfer identity mismatch')
    version=int(match[1]);original_sha=match[2]
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        if sorted(z.namelist())!=['SHA256','market.sqlite','runs.json'] or sum(i.file_size for i in z.infolist())>MAX_BYTES or z.getinfo('runs.json').file_size>4096:
            raise ValueError('Invalid transfer')
        manifest=json.loads(z.read('runs.json'))
        if manifest!={'format':'kli-sales-transfer-v1','library_version':version,'library_sha256':original_sha}:
            raise ValueError('Transfer manifest mismatch')
    return version,original_sha

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive',type=Path);p.add_argument('version',type=int);p.add_argument('output_dir',type=Path)
    a=p.parse_args()
    if a.archive.stat().st_size>MAX_BYTES:raise SystemExit('Archive limit')
    name,data=compact(a.archive.read_bytes(),a.version)
    a.output_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
    target=a.output_dir/name
    fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as f:f.write(data)
    print(json.dumps({'file':str(target),'sha256':sha(data),'bytes':len(data)}))

if __name__=='__main__':main()
