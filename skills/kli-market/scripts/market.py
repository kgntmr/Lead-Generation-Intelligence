"""Private KLI snapshot tool. Only reads data members of the input archive."""
import datetime as dt, hashlib, json, os, re, sqlite3, sys, tempfile, unicodedata, zipfile
from pathlib import Path
from urllib.parse import urlsplit

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def dump(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(',',':'))

def sha(b):
    return hashlib.sha256(b).hexdigest()

def digest(v):
    return sha(dump(v).encode())

def key(kind,v):
    return kind+':'+digest(v)[:32]

def token(v):
    v=v.casefold().translate(str.maketrans({'ø':'o','ł':'l','æ':'ae','œ':'oe','đ':'d'}))
    return re.sub('[^a-z0-9]','',unicodedata.normalize('NFKD',v))

def normalize(s):
    return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',s).casefold()))

def company_key(s):
    n=normalize(s.replace('&',' and ').replace("'","").replace('’',''))
    return ' '.join(map(token,re.sub(r'\s+(?:(?:ltd|limited|plc|dac|teoranta)\s*)+$','',n).split()))

def host(url):
    u=urlsplit(url)
    check(u.scheme=='https' and u.hostname and '.' in u.hostname and not u.username and not u.password,'Public HTTPS evidence required')
    return u.hostname.removeprefix('www.')

def integrity(c):
    check(c.execute('pragma application_id').fetchone()==(0x4B4C4931,), 'Wrong database')
    check(c.execute('pragma integrity_check').fetchall()==[('ok',)] and not c.execute('pragma foreign_key_check').fetchall(),'Database integrity failed')

def counts(c):
    return {t:c.execute('select count(*) from '+t).fetchone()[0] for t in ['entities','claims','suppressions']}

def apply(c,b):
    aliases={}
    def resolve(x):
        x=aliases.get(x,x)
        row=c.execute('select kind from entities where id=?',(x,)).fetchone()
        check(row and not c.execute('select 1 from suppressions where entity_id=?',(x,)).fetchone(),'Unknown or suppressed entity')
        return x,row[0]
    for e in b.get('entities',[]):
        name=e['name'].strip()
        k=e['kind']
        check(k in ('research_company','research_person') and name and e['ref'].startswith('@') and e['ref'] not in aliases,'Invalid entity')
        if k=='research_company':
            d=e['domain'].lower().removeprefix('www.')
            check(re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}',d),'Invalid domain')
            native=digest([company_key(name),d])
        else:
            company,kind=resolve(e['company'])
            check(kind=='research_company' and len(name.split())>1,'Invalid employer or name')
            anchor=['mention',e['url'],e['concept']]
            host(e['url'])
            if e.get('profile'):
                check(host(e['profile']).split('.')[-2:]==['linkedin','com'] and urlsplit(e['profile']).path.startswith('/in/'),'Invalid profile')
                anchor=['profile',e['profile'].casefold()]
            native=digest([company,[token(x) for x in name.split()],anchor])
        ident=key(k,native)
        for old,label in c.execute('select id,label from entities where kind=?',(k,)):
            check((old==ident and label==name) or (old!=ident and company_key(label)!=company_key(name)),'Resolve identity collision manually')
        c.execute('insert into entities(id,kind,label,native_id,name_key) values(?,?,?,?,?) on conflict(id) do nothing',
                  (ident,k,name,native,re.sub(r'\b(?:limited|ltd|teoranta|dac|plc|uc)\s*$','',normalize(name)).strip()))
        aliases[e['ref']]=resolve(ident)[0]
    used=set()
    for f in b.get('facts',[]):
        sub,kind=resolve(f['subject'])
        obj,other=resolve(f['object']) if f.get('object') else (None,None)
        used.update([sub,obj])
        pred=f['field']
        check(re.fullmatch('[a-z][a-z0-9_]{1,60}',pred) and f.get('reported') and f.get('as_of'),'Missing evidence')
        check(pred not in ('qualification_evidence','registry_observation','employer_mention','published_email','published_phone'),'Use pending research fields')
        url=f['url']
        h=host(url)
        seen=dt.date.fromisoformat(f['checked'])
        days=int(f.get('days',90))
        check(1<=days<=366 and f['basis'] in ['observed','corroborated','historical','conflicting','inferred','predicted'],'Review evidence basis')
        status='inferred' if f['basis'] in ['inferred','predicted'] else 'pending'
        v={k:f[k] for k in ('reported','checked','as_of','basis')}
        v.update(review_due=str(seen+dt.timedelta(days=days)),caveat=f.get('note',''))
        import people_links
        if (kind=='research_person' and other=='research_person') or pred in people_links.TYPES:
            check(kind==other=='research_person','Professional relationship requires two resolved people')
            sub,obj,v['reported']=people_links.validate(sub,obj,pred,v,resolve)
            used.update(v['reported']['context_company_ids'])
            if people_links.same_evidence(c,sub,obj,pred,v,url):continue
        import market_intel
        if pred in market_intel.FIELDS:
            check(sub!=obj,'Market intelligence cannot link an entity to itself')
            v['reported']=market_intel.validate(pred,kind,other,v,url,resolve)
        if pred=='prospect_seed':
            r=f['reported']
            check(kind=='research_company' and other in (None,'research_person') and status=='pending'
                  and isinstance(r,dict) and all(r.get(k) for k in ('seed_id','input_name','input_company','resolution','scope','next_step')),
                  'Invalid prospect seed')
            # Stable seed ID may be updated, but not silently reassigned.
            for oldsub,oldobj,oldvalue in c.execute("select subject_id,object_id,value_json from claims where predicate='prospect_seed'"):
                old=json.loads(oldvalue)['reported']
                if isinstance(old,dict) and old.get('seed_id')==r['seed_id']:
                    check(oldsub==sub and (oldobj is None or oldobj==obj),'Resolve seed identity change manually')
        if pred=='candidate_role':
            check(kind=='research_person' and other=='research_company' and status=='pending','Invalid role')
            v.update(name=c.execute('select label from entities where id=?',(sub,)).fetchone()[0],profile=f.get('profile'),title=f['reported'],concept=f['concept'])
        sid=key('src',url)
        stamp=str(seen)+'T00:00:00+00:00'
        fingerprint=digest([sub,pred,v,obj,url])
        sn=key('snapshot',[sid,fingerprint])
        cid=key('claim',[sub,pred,v,obj,sn,url,None,None])
        c.execute('insert into sources(id,publisher,url,approved_local,origin_family) values(?,?,?,?,?) on conflict(id) do nothing',(sid,h,url,1,h))
        c.execute('insert into snapshots(id,source_id,sha256,retrieved_at,record_count) values(?,?,?,?,1) on conflict(id) do nothing',(sn,sid,fingerprint,stamp))
        c.execute('insert into claims(id,subject_id,predicate,object_id,value_json,snapshot_id,locator,origin_family,observed_at,status,origin_status) values(?,?,?,?,?,?,?,?,?,?,?) on conflict(id) do nothing',(cid,sub,pred,obj,dump(v),sn,url,h,stamp,status,status))
    check(set(aliases.values())<=used,'Orphan entity')

def main():
    os.umask(0o077)
    _,action,src,*args=sys.argv
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'market.sqlite'
        with zipfile.ZipFile(src) as z:
            check(sum(x.file_size for x in z.infolist())<512*1024**2,'Review archive size')
            data=z.read('market.sqlite')
            check(sha(data)==z.read('SHA256').decode().strip(),'Checksum mismatch')
            journal=json.loads(z.read('runs.json')) if 'runs.json' in z.namelist() else []
        path.write_bytes(data)
        c=sqlite3.connect(path)
        c.execute('pragma trusted_schema=off')
        c.execute('pragma foreign_keys=on')
        integrity(c)
        before=counts(c)
        print(dump(before))
        if action in ('market-sources','market-overview','market-lookalikes','market-paths'):
            import market_intel
            if action=='market-sources':
                check(len(args)==1,'market-sources INPUT.zip YYYY-MM-DD')
                result=market_intel.source_registry(c,args[0])
            elif action=='market-overview':
                check(2<=len(args)<=3,'market-overview INPUT.zip YYYY-MM-DD PROFILE [limit]')
                result=market_intel.report(c,args[0],args[1],int(args[2]) if len(args)>2 else 25)
            elif action=='market-lookalikes':
                check(3<=len(args)<=4,'market-lookalikes INPUT.zip YYYY-MM-DD PROFILE SEED_ID [limit]')
                result=market_intel.lookalikes(c,args[0],args[1],args[2],int(args[3]) if len(args)>3 else 10)
            else:
                check(2<=len(args)<=3,'market-paths INPUT.zip YYYY-MM-DD SEED_ID [limit]')
                result=market_intel.paths(c,args[0],args[1],int(args[2]) if len(args)>2 else 25)
            print(dump(result))
            return
        if action=='metrics':
            import metrics
            print(dump(metrics.inventory(c)))
            return
        if action=='people-links':
            import people_links
            print(dump(people_links.inventory(c,args,include_records=bool(args))))
            return
        if action=='prospects':
            import prospects
            check(1<=len(args)<=2,'prospects INPUT.zip YYYY-MM-DD [limit-per-pool]')
            print(dump(prospects.select(c,args[0],int(args[1]) if len(args)>1 else 3)))
            return
        if action=='cohort':
            # Historical journal only; never use as the live recurring pool.
            import intelligence
            eligible={row[0] for row in c.execute("select id from entities where kind='research_company' and not exists(select 1 from suppressions where entity_id=entities.id)")}
            pinned=next((r['lesson']['benchmark_cohort'] for r in journal if isinstance(r.get('lesson'),dict) and r['lesson'].get('benchmark_cohort')),[])
            members=sorted(eligible.intersection(pinned))
            print(dump(dict(members=members,rotation=intelligence.rotation(members,args[0]) if args else [])))
            return
        if action=='segments':
            import segments
            segments.show(c,args)
            return
        if action=='read':
            print(dump(journal[-5:]))
            if args:
                for row in c.execute("""select a.id,a.label,b.id,b.label,f.predicate,f.value_json,f.locator,f.status from claims f join entities a on a.id=f.subject_id left join entities b on b.id=f.object_id where f.status in ('observed','accepted','pending','inferred') and not exists(select 1 from suppressions where entity_id in (a.id,b.id)) order by a.label,f.predicate"""):
                    import people_links
                    if people_links.visible(c,row[5]) and any(q.casefold() in dump(row).casefold() for q in args):print(dump(row))
            return
        check(action=='append' and len(args)==2,'append INPUT.zip batch.json OUTPUT.zip')
        batch=json.loads(Path(args[0]).read_text())
        import segments
        with c:
            apply(c,batch)
            segments.update(c,batch)
        integrity(c)
        after=counts(c)
        c.close()
        data=path.read_bytes()
        run=dict(batch=digest(batch),before=before,after=after,lesson=batch['lesson'],date=batch['date'],parent=sha(Path(src).read_bytes()))
        if not any(j['batch']==run['batch'] for j in journal):journal.append(run)
        with zipfile.ZipFile(args[1],'x',zipfile.ZIP_DEFLATED) as z:
            z.writestr('market.sqlite',data)
            z.writestr('SHA256',sha(data))
            z.writestr('runs.json',dump(journal))
        print(dump(after))
if __name__=='__main__':main()
