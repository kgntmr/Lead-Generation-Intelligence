"""Private market classifications and independent targeting history."""
import json,re

def ok(test):
    if not test: raise ValueError('Check profile, evidence or company reference')

def schema(c):
    for sql in [
      'create table if not exists market_profiles (name text, revision integer, data text not null, primary key(name,revision))',
      'create table if not exists market_segments (company text references entities(id), revision integer, data text not null, primary key(company,revision))',
      'create table if not exists market_events (profile text, company text references entities(id), data text, primary key(profile,company,data))']:
        c.execute(sql)

def latest(c,table,field):
    result={}
    for name,payload in c.execute(f'select {field},data from {table} order by revision'):
        result[name]=json.loads(payload)
    return result

def version(c,table,field,name,obj):
    data=json.dumps(obj,sort_keys=True,ensure_ascii=False)
    old=c.execute(f'select revision,data from {table} where {field}=? order by revision desc limit 1',(name,)).fetchone()
    if not old or old[1]!=data:
        c.execute(f'insert into {table} values(?,?,?)',(name,old[0]+1 if old else 1,data))

def companies(c):
    return dict(c.execute("select id,label from entities where kind='research_company' and id not in (select entity_id from suppressions) order by label"))

def update(c,b):
    if not any(k in b for k in ('profiles','segments','events')):return
    schema(c)
    available=companies(c)
    for p in b.get('profiles',[]):
        ok(p['name'] and p['state'] in ('active','draft') and p['industries'] and p['roles'])
        ok(all(isinstance(x,str) and x.strip() for x in p['industries']+p['roles']))
        version(c,'market_profiles','name',p['name'],p)
    profiles=latest(c,'market_profiles','name')
    for s in b.get('segments',[]):
        ok(s['company'] in available and s['industries'] and s['subindustry'] and s['checked'] and s['sources'])
        ok(all(isinstance(x,str) and x.strip() for x in s['industries']))
        for k in ('employees','revenue_eur'):
            if k in s:
                lo,hi=s[k]
                ok(lo>=0 and (hi is None or hi>=lo))
        version(c,'market_segments','company',s['company'],s)
    for e in b.get('events',[]):
        ok(e['profile'] in profiles and e['company'] in available and e['date'] and e['kind'] in ('score','outreach','review') and e['evidence'])
        if e['kind']=='score':ok(0<=e['earned']<=e['known']<=100)
        c.execute('insert or ignore into market_events values(?,?,?)',(e['profile'],e['company'],json.dumps(e,sort_keys=True)))

def screen(s,p):
    if not s:return 'Unclassified'
    if not set(s['industries']).intersection(p['industries']):return 'No matching tag'
    pending=[]
    for field in ('employees','revenue_eur'):
        if field not in p:continue
        low,high=p[field]
        if field not in s:
            pending.append(field)
            continue
        a,b=s[field]
        if (b is not None and b<low) or (high is not None and a>high):return 'Outside reported '+field+' range'
        if a<low or (high is not None and (b is None or b>high)):pending.append(field)
    return 'Review '+', '.join(pending) if pending else 'Provisional match'

def show(c,args):
    schema(c)
    profiles=latest(c,'market_profiles','name')
    if not args:
        for p in profiles.values():print(json.dumps(p,ensure_ascii=False))
        return
    name,*tags=args
    p=profiles.get(name)
    ok(p or name=='*')
    segments=latest(c,'market_segments','company')
    for ident,label in companies(c).items():
        s=segments.get(ident,{})
        if tags and not all(any(t.casefold() in x.casefold() for x in s.get('industries',[])+[s.get('subindustry','')]) for t in tags):continue
        events=[json.loads(r[0]) for r in c.execute('select data from market_events where profile=? and company=? order by rowid',(name,ident))]
        print(json.dumps(dict(id=ident,label=label,classification=s,profile=name,screen=screen(s,p) if p else 'All',events=events),ensure_ascii=False))
