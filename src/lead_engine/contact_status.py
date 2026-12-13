"""R04/A7: truthful contact + verification status (D2 = one capped verifier).

Contact preference: published named address > pattern-inferred address (>=2
distinct named examples on the domain, labelled INFERRED) > published company
channel > unknown. A found address is never reported as verified.

Mailbox status comes only from an independent verifier, and only while its
owner-approved budget allows. With ``paid_eur_max == 0`` (the default until a
named vendor and its DPA are signed off) every mailbox is ``not_checked``.
SMTP RCPT probing and test sends are never performed.

Cloudflare email obfuscation (``/cdn-cgi/l/email-protection``) is a publisher
anti-harvesting control: it is detected and reported, never decoded.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from bs4 import BeautifulSoup
from .verification import verify_address, interpret_provider

def obfuscated_email(raw):
    soup=BeautifulSoup(raw,'html.parser')
    return bool(soup.select('[data-cfemail], a[href*="/cdn-cgi/l/email-protection"]')) or b'__cf_email__' in raw

def pattern_supported(examples):
    """examples: distinct named-person local parts observed on ONE domain."""
    return len({e.lower() for e in examples if e and '@' not in e})>=2

def classify(*, published_named=None, inferred=None, inferred_examples=(), channel=None, obfuscated=False):
    if published_named:return {'address_origin':'published','value':published_named}
    if inferred and pattern_supported(inferred_examples):return {'address_origin':'inferred','value':inferred,'label':'INFERRED'}
    if channel:return {'address_origin':'company_channel','value':channel}
    return {'address_origin':'unknown','value':None,'reason':'obfuscated_on_site' if obfuscated else 'not_published'}

@dataclass
class BudgetedVerifier:
    """Wraps an approved verifier callable with a hard owner cap."""
    name:str
    check:object=None
    paid_eur_max:float=0.0
    eur_per_check:float=0.0
    max_checks:int=150
    used:int=field(default=0)

    def allowed(self):
        return (self.check is not None and self.paid_eur_max>0 and self.used<self.max_checks
            and (self.used+1)*self.eur_per_check<=self.paid_eur_max)

    def mailbox(self,address):
        if not self.allowed():return 'not_checked'
        self.used+=1
        result=self.check(address)
        if not isinstance(result,dict):return 'unknown'
        return interpret_provider(result)

def status(address, *, origin, verifier=None, allow_dns=False, resolver=None):
    base=verify_address(address,allow_dns=allow_dns,resolver=resolver)
    mailbox='not_checked'
    # Inferred addresses are never sent to a verifier as if they were evidence of
    # a person; only published addresses are assessed (address_origin kept).
    if base['syntax']=='valid' and origin=='published' and verifier is not None:mailbox=verifier.mailbox(address)
    return {'address_origin':origin,'syntax_status':base['syntax'],'dns_status':base['dns'],'mailbox_status':mailbox,
        'verified':mailbox=='provider_reports_valid'}
