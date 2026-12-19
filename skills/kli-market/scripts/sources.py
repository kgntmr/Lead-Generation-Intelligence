"""Public domain and archive checks. HTML parsing is local and never follows links."""
import argparse, json, re
from html.parser import HTMLParser
from urllib.parse import urlsplit, unquote
from urllib.request import urlopen
from datetime import datetime

def host(value):
    h=value.lower().rstrip('.')
    if len(h)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',h):
        raise ValueError('Public domain required')
    return h

def mx(domain,data):
    name=host(domain)
    q=data.get('Question',[])
    if len(q)!=1 or q[0].get('type')!=15 or q[0].get('name','').lower().rstrip('.')!=name or data.get('TC'):
        return 'unresolved'
    if data.get('Status')==3:return 'NXDOMAIN'
    if data.get('Status')!=0:return 'unresolved'
    answers=[a for a in data.get('Answer',[]) if a.get('type')==15]
    if not answers:return 'no explicit MX'
    for a in answers:
        if a.get('name','').lower().rstrip('.')!=name:return 'review alias'
        if a.get('data')=='0 .':return 'null MX' if len(answers)==1 else 'unresolved'
        try:
            priority,server=a['data'].split()
            if not 0<=int(priority)<=65535:return 'unresolved'
            host(server)
        except (ValueError,KeyError):return 'unresolved'
    return 'MX present'

def snapshot(domain,data):
    c=data.get('archived_snapshots',{}).get('closest',{})
    if c.get('available') is not True or str(c.get('status'))!='200':return None
    stamp=c.get('timestamp','')
    if not re.fullmatch('[0-9]{14}',stamp):return None
    try:datetime.strptime(stamp,'%Y%m%d%H%M%S')
    except ValueError:return None
    url=c.get('url','')
    m=re.fullmatch(r'https?://web\.archive\.org/web/'+stamp+r'/(https?://[^\s]+)',url)
    if not m:return None
    link=urlsplit(m[1])
    if link.username or link.password or link.netloc not in {link.hostname, str(link.hostname)+(':80' if link.scheme=='http' else ':443')} or not link.hostname:return None
    if link.hostname.removeprefix('www.')!=host(domain).removeprefix('www.'):return None
    return 'https://web.archive.org/web/'+stamp+'/'+m[1]

def check(domain,year=None):
    domain=host(domain)
    if year:
        if not re.fullmatch(r'[12]\d{3}',str(year)):raise ValueError('year')
        urls=['https://archive.org/wayback/available?url='+domain+'&timestamp='+str(year)+'0101']
    else:urls=['https://dns.google/resolve?name='+domain+'&type='+t for t in ('MX','15')]
    for url in urls:
        try:
            with urlopen(url,timeout=12) as response:data=json.loads(response.read(256000))
            return dict(source=url,result=snapshot(domain,data) if year else mx(domain,data))
        except (OSError,ValueError):continue
    return dict(source=url,result='unresolved')

class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links=set()
        self.blocks=[]
        self.buf=None
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='script' and (a.get('type') or '').split(';')[0].lower()=='application/ld+json':self.buf=[]
        if tag=='a':
            v=unquote((a.get('href') or '').split('?')[0]).strip()
            v=re.sub(r'^https?://web[.]archive[.]org/web/[0-9]{14}/(?=tel:|mailto:)','',v,flags=re.I)
            if v.lower().startswith(('tel:','mailto:')):self.links.add(v[:200])
    def handle_data(self,s):
        if self.buf is not None:self.buf.append(s)
    def handle_endtag(self,tag):
        if tag=='script' and self.buf is not None:
            try:self.walk(json.loads(''.join(self.buf)))
            except (ValueError,RecursionError):pass
            self.buf=None
    def walk(self,obj):
        if isinstance(obj,list):
            for item in obj:self.walk(item)
        elif isinstance(obj,dict):
            if obj.get('@type') in ('Person','Organization','Corporation','LocalBusiness','ContactPoint'):
                self.blocks.append({k:v[:300] for k,v in obj.items() if isinstance(v,str) and k in ('@type','name','jobTitle','contactType','email','telephone','url')})
            for v in obj.values():self.walk(v)

def extract(path):
    with open(path,'rb') as f:raw=f.read(4_000_000)
    parser=Page()
    parser.feed(raw.decode('utf-8','replace'))
    parser.close()
    return dict(unattributed=sorted(parser.links),review_blocks=parser.blocks)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=['mx','archive','html'])
    p.add_argument('value')
    p.add_argument('--year',default='2023')
    a=p.parse_args()
    print(json.dumps(extract(a.value) if a.mode=='html' else check(a.value,a.year if a.mode=='archive' else None),indent=2))
