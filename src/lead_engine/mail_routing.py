"""Domain-only DNS diagnostics. Never probes or enumerates mailboxes."""
import os,time,errno,ipaddress,re
from datetime import timedelta
import dns.resolver,dns.exception
from sqlalchemy import Table,Column,String,Text,DateTime,select,delete
from .store import m
from .production_store import utcnow,aware
import json

cache=Table('email_domain_validation',m,
    Column('domain',String(253),primary_key=True),Column('result_json',Text,nullable=False),
    Column('expires_at',DateTime(timezone=True),nullable=False))
STATES={'MAIL_ROUTING_PRESENT','NO_MAIL_SERVICE','DOMAIN_NOT_FOUND','DNS_TEMPORARY_FAILURE','DNS_CHECK_BLOCKED','NOT_CHECKED'}
def valid_domain(value):
    if not isinstance(value,str) or len(value)>253 or value!=value.strip() or value.endswith('.'):return None
    try:domain=value.encode('idna').decode('ascii').lower()
    except UnicodeError:return None
    if len(domain)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',domain):return None
    if domain.endswith(('.local','.internal','.localhost','.invalid','.onion')):return None
    return domain
def resolver_from_env():
    resolver=dns.resolver.Resolver()
    raw=os.environ.get('KW_EMAIL_DNS_RESOLVERS','')
    if raw:
        values=[str(ipaddress.ip_address(x.strip())) for x in raw.split(',')]
        if not 1<=len(values)<=3:raise ValueError('DNS resolver budget')
        resolver.nameservers=values
    resolver.timeout=1.5;resolver.lifetime=3
    return resolver
def check(domain,*,enabled=False,resolver=None,retries=1):
    if not valid_domain(domain) or not 0<=retries<=1:raise ValueError('Invalid domain or retry budget')
    domain=valid_domain(domain)
    mode='fixture' if resolver is not None else 'live' if enabled else 'disabled'
    def result(status,reason,attempts=0,ttl=300,route=None):
        return {'status':status,'reason':reason,'attempts':attempts,'ttl_seconds':max(60,min(int(ttl),86400)),
                'route_type':route,'mode':mode,'checked_at':utcnow().isoformat() if enabled else None,'mailbox_verification':'NOT_CHECKED'}
    if not enabled:return result('NOT_CHECKED','DNS disabled')
    try:r=resolver or resolver_from_env()
    except (dns.resolver.NoResolverConfiguration,OSError,ValueError):return result('DNS_CHECK_BLOCKED','Resolver unavailable or misconfigured')
    attempts=0
    def resolve(kind):
        nonlocal attempts
        for n in range(retries+1):
            attempts+=1
            try:return r.resolve(domain,kind)
            except dns.exception.Timeout:
                if n==retries:raise
                if resolver is None:time.sleep(.15*(2**n))
    def ttl(answer):return getattr(getattr(answer,'rrset',None),'ttl',300)
    try:
        try:
            mx=resolve('MX');targets=[str(row.exchange).rstrip('.') for row in mx]
            if targets==['']:return result('NO_MAIL_SERVICE','Explicit null MX',attempts,ttl(mx),'null_mx')
            if not targets or any(not x for x in targets):return result('DNS_TEMPORARY_FAILURE','Invalid or empty MX answer',attempts)
            return result('MAIL_ROUTING_PRESENT','MX routing present; mailbox untested',attempts,ttl(mx),'mx')
        except dns.resolver.NoAnswer:
            for kind in ('A','AAAA'):
                try:
                    answer=resolve(kind)
                    if answer:return result('MAIL_ROUTING_PRESENT','Implicit address-record route possible; mailbox untested',attempts,ttl(answer),'implicit_'+kind.lower())
                except dns.resolver.NoAnswer:continue
            return result('NO_MAIL_SERVICE','No MX or address fallback',attempts)
    except dns.resolver.NXDOMAIN:return result('DOMAIN_NOT_FOUND','NXDOMAIN',attempts)
    except dns.resolver.NoNameservers as e:
        errors=e.kwargs.get('errors',[]) if hasattr(e,'kwargs') else []
        refused=any('REFUSED' in str(item).upper() for item in errors)
        return result('DNS_CHECK_BLOCKED' if refused else 'DNS_TEMPORARY_FAILURE','Resolver refused query' if refused else 'No usable nameservers',attempts)
    except PermissionError:return result('DNS_CHECK_BLOCKED','Resolver access denied',attempts)
    except OSError as e:return result('DNS_CHECK_BLOCKED' if e.errno in {errno.EACCES,errno.EPERM,errno.ENETUNREACH,errno.EHOSTUNREACH} else 'DNS_TEMPORARY_FAILURE','DNS transport unavailable',attempts)
    except (dns.exception.DNSException,TimeoutError):return result('DNS_TEMPORARY_FAILURE','DNS timeout or temporary failure',attempts)

def check_with_policy(domain,*,enabled=False,resolver=None,retries=1,supplementary=False):
    """Optional SPF and DMARC are configuration signals only, not validation.

    Keep record contents private; report only presence/ambiguity and failures.
    """
    base=check(domain,enabled=enabled,resolver=resolver,retries=retries)
    if not enabled or not supplementary:return base
    if base['status'] in {'DOMAIN_NOT_FOUND','DNS_CHECK_BLOCKED','DNS_TEMPORARY_FAILURE'}:
        base['supplementary']={'spf':'NOT_CHECKED','dmarc':'NOT_CHECKED'}
        return base
    try:r=resolver or resolver_from_env()
    except (OSError,ValueError,dns.exception.DNSException):
        base['supplementary']={'spf':'UNAVAILABLE','dmarc':'UNAVAILABLE'}
        return base
    signals={}
    for name,prefix,rr in [('spf','v=spf1',valid_domain(domain)),('dmarc','v=dmarc1','_dmarc.'+valid_domain(domain))]:
        try:
            answer=r.resolve(rr,'TXT')
            records=[b''.join(row.strings).decode('utf-8',errors='replace').lower() for row in answer]
            matches=sum(v.startswith(prefix) for v in records)
            signals[name]='PRESENT' if matches==1 else 'AMBIGUOUS' if matches>1 else 'ABSENT'
        except (dns.resolver.NXDOMAIN,dns.resolver.NoAnswer):signals[name]='ABSENT'
        except (OSError,dns.exception.DNSException,TimeoutError):signals[name]='UNAVAILABLE'
    base['supplementary']=signals
    return base

def cached(c,domain):
    row=c.execute(select(cache).where(cache.c.domain==domain,cache.c.expires_at>utcnow())).mappings().first()
    if not row:return None
    v=json.loads(row['result_json'])
    from .research_controls import fixture_dns
    if (v.get('mode')!='live' and not (v.get('mode')=='fixture' and fixture_dns())) or v.get('status') not in STATES:return None
    return v

def save(c,domain,result):
    from .research_controls import fixture_dns
    if result['mode']!='live' and not (result['mode']=='fixture' and fixture_dns()):return
    builder=None
    if c.dialect.name=='postgresql':
        from sqlalchemy.dialects.postgresql import insert as builder
    else:
        from sqlalchemy.dialects.sqlite import insert as builder
    values={'domain':domain,'result_json':json.dumps(result,sort_keys=True),'expires_at':utcnow()+timedelta(seconds=result['ttl_seconds'])}
    c.execute(builder(cache).values(**values).on_conflict_do_update(index_elements=[cache.c.domain],set_={k:v for k,v in values.items() if k!='domain'}))

def prune(c):
    return c.execute(delete(cache).where(cache.c.expires_at<=utcnow())).rowcount
