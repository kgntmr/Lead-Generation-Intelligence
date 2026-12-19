"""Offline regression examples, synthetic only."""
from discover import phone_status,plan
from direct import propose,holdout
def run():
    n='0870000000'
    assert 'reuse' in plan('Sample','example.org','A Person',n)
    assert phone_status('00353 87 000 0000',[n],[],[]).startswith('named')
    assert phone_status(n,[n],['+353 (0)87 0000000'],[]).startswith('shared')
    assert phone_status(n,[n],[],[n]).startswith('shared')
    assert phone_status(n,[],[],[])=='unattributed'
    assert phone_status('123',[],[],[])=='review format'
    u='https://example.org/team'
    e=[dict(first=a,last=b,email=c+'@example.org',reviewed=True,source=u) for a,b,c in [('Lee','One','lone'),('Kay','Two','ktwo'),('Kim','Three','kthree'),('Ann-Lee','Four','alfour')]]
    t=dict(first='Test',last='Five',reviewed=True,role_source=u)
    d=dict(domain='example.org',examples=e,targets=[t])
    assert propose(d)[0]['address']=='tfive@example.org'
    assert holdout('example.org',e+e)==dict(exact=3,wrong=0,abstained=1)
    assert not propose(dict(d,examples=e+[dict(e[0],email='lee.one@example.org')]))
    assert not propose(dict(d,targets=[dict(t,first='Test-Lee')]))
    for k in ('stale','ambiguous','suppressed'):
        assert not propose(dict(d,targets=[dict(t,**{k:True})]))
    for k in ('predicted','shared','stale','ambiguous','suppressed'):
        assert not propose(dict(d,examples=[e[0],dict(e[1],**{k:True})]))
if __name__=='__main__':
    run()
    print('Discovery checks passed')
