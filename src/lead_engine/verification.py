"""Transport checks only; no SMTP probes, test messages or paid calls."""
from __future__ import annotations
import dns.resolver
from .enrichment import normalize_email

def dns_status(domain,resolver=None):
    resolver=resolver or dns.resolver.Resolver(); resolver.lifetime=5; resolver.timeout=2
    try:
        answer=resolver.resolve(domain,'MX')
        targets=[str(r.exchange).rstrip('.') for r in answer]
        if targets==['']:return 'null_mx'
        if any(not t for t in targets):return 'invalid_mx_configuration'
        return 'mx_present' if targets else 'unknown'
    except dns.resolver.NXDOMAIN:return 'domain_not_found'
    except dns.resolver.NoAnswer:
        for rr in ('A','AAAA'):
            try:
                if resolver.resolve(domain,rr):return 'implicit_mx_possible'
            except dns.resolver.NXDOMAIN:return 'domain_not_found'
            except dns.resolver.NoAnswer:continue
            except Exception:return 'unknown'
        return 'no_mail_route_found'
    except Exception:return 'unknown'

def verify_address(email,*,allow_dns=False,resolver=None):
    normalized=normalize_email(email)
    if not normalized:return {'syntax':'invalid','dns':'not_tested','mailbox':'not_tested','catch_all':'unknown'}
    return {'syntax':'valid','dns':dns_status(normalized.rsplit('@',1)[1],resolver) if allow_dns else 'not_tested','mailbox':'not_tested','catch_all':'unknown'}

def interpret_provider(result):
    if result.get('catch_all') is True:return 'catch_all_unknown_mailbox'
    if result.get('blocked') is True:return 'blocked_unknown'
    if result.get('status')=='valid' and result.get('mailbox_check') is True and result.get('catch_all') is False:return 'provider_reports_valid'
    if result.get('status')=='invalid':return 'provider_reports_invalid'
    return 'unknown'
