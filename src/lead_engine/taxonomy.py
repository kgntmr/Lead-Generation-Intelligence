"""Pinned, versioned occupation vocabulary import; no unreviewed alias promotion."""
import csv,hashlib,json,unicodedata
from pathlib import Path
from .titles import normalized

def load_source(path,sha256):
    p=Path(path);raw=p.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=sha256:raise ValueError('Taxonomy hash mismatch')
    return raw.decode('utf-8-sig')

def build(esco,esco_sha,onet,onet_sha,version):
    import io
    if not version or len(version)>100:raise ValueError('Version required')
    rows=[];seen=set()
    def add(source,concept,label,kind):
        label=' '.join(label.split())
        if not 2<=len(label)<=120:return
        key=(source,concept,normalized(label))
        if key in seen:return
        seen.add(key);rows.append({'source':source,'concept':concept,'label':label,'kind':kind})
    for r in csv.DictReader(io.StringIO(load_source(esco,esco_sha))):
        concept=r['conceptUri'];add('ESCO',concept,r['preferredLabel'],'preferred')
        for label in r.get('altLabels','').splitlines():add('ESCO',concept,label,'alternative')
    for r in csv.DictReader(io.StringIO(load_source(onet,onet_sha)),delimiter='\t'):
        concept=r['O*NET-SOC Code'];add('ONET',concept,r.get('Job Title') or r['Alternate Title'],'job_title')
    return {'version':version,'sources':{'ESCO':esco_sha,'ONET':onet_sha},'licences':{'ESCO':'European Commission ESCO reuse terms, attribution retained','ONET':'O*NET database terms, attribution retained'},'items':sorted(rows,key=lambda x:(normalized(x['label']),x['source'],x['concept']))}

def search(index,query,limit=50):
    if not 1<=limit<=100:raise ValueError('Invalid limit')
    q=normalized(query)
    if not q:return []
    candidates=[r for r in index['items'] if q in normalized(r['label'])]
    return sorted(candidates,key=lambda r:(normalized(r['label'])!=q,not normalized(r['label']).startswith(q),len(r['label']),r['label']))[:limit]
def main():
    import argparse
    p=argparse.ArgumentParser()
    for arg in ('esco','esco-sha','onet','onet-sha','version','output'):p.add_argument('--'+arg,required=True)
    a=p.parse_args();obj=build(a.esco,a.esco_sha,a.onet,a.onet_sha,a.version)
    Path(a.output).write_text(json.dumps(obj,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({'version':a.version,'labels':len(obj['items'])}))
if __name__=='__main__':main()
