"""Internal, process-local experiment switches, never request/API parameters.

Only controlled private benchmark processes may disable acquisition methods.
Permission, suppression, domain ownership and conflict safeguards always apply.
"""
from contextlib import contextmanager
from contextvars import ContextVar,copy_context

METHODS=frozenset({'document_mining','domain_resolution','pattern_analysis','candidate_generation','reverse_discovery','entity_reconciliation','graph_reuse','evidence_ranking','domain_validation'})
_disabled=ContextVar('kw_disabled_research_methods',default=frozenset())

def active(method):return method not in _disabled.get()
def disabled():return _disabled.get()

@contextmanager
def experiment_without(methods):
    value=frozenset(methods)
    if not value<=METHODS:raise ValueError('Unknown research method')
    tok=_disabled.set(value)
    try:yield
    finally:_disabled.reset(tok)

def submit_context(pool,fn,*args):
    return pool.submit(copy_context().run,fn,*args)

def projection_methods():
    projection={'pattern','generation','reverse','ranking','dns_cache'}
    mapping={'pattern_analysis':'pattern','candidate_generation':'generation','reverse_discovery':'reverse','evidence_ranking':'ranking','domain_validation':'dns_cache'}
    return projection-{v for k,v in mapping.items() if not active(k)}


# Fixture DNS is private to the explicitly isolated replay process. Production
# projections and caches never accept synthetic resolver receipts by default.
_fixture_dns=ContextVar('kw_fixture_dns',default=False)
def fixture_dns():return _fixture_dns.get()
@contextmanager
def allow_fixture_dns():
    token=_fixture_dns.set(True)
    try:yield
    finally:_fixture_dns.reset(token)
