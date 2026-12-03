import json
from datetime import date
import pytest
from lead_engine.release_security import assess,REQUIRED
from lead_engine.suppression_ledger import export,replay
from lead_engine.store import Store,entities
from sqlalchemy import select


def scan(severity='HIGH',version='1'):
    item={'VulnerabilityID':'CVE-2099-0001','PkgName':'fixture','InstalledVersion':version,'Severity':severity}
    return {'Results':[{'Target':'test-image','Vulnerabilities':[item,item]}]}


def review(**changes):
    r={k:'synthetic evidence' for k in REQUIRED}
    r.update(target='test-image',id='CVE-2099-0001',package='fixture',installed='1',severity='HIGH',
        disposition='not_applicable',advisories=['https://example.org/advisory'],
        reviewed_on='2026-12-01',review_expires='2026-12-20')
    r.update(changes)
    return r


def evaluate(items,data=None,today=date(2026,12,3)):
    return assess(data or scan(),{'schema_version':1,'reviews':items},today=today)


def test_dependency_gate_exact_component_and_expiry():
    result=evaluate([])
    assert result['unique_identifiers']==1 and result['affected_components']==1
    assert result['severe_blockers']==1 and not result['release_allowed']
    assert evaluate([review()])['release_allowed']
    assert not evaluate([review()],scan(version='2'))['release_allowed']
    assert not evaluate([review()],scan(severity='CRITICAL'))['release_allowed']
    assert not evaluate([review()],today=date(2026,12,20))['release_allowed']
    assert not evaluate([review(evidence_ref='')])['release_allowed']
    assert not evaluate([],scan(severity='LOW'))['release_allowed']
    with pytest.raises(ValueError):evaluate([review(),review()])


def test_risk_acceptance_requires_explicit_owner_record():
    assert not evaluate([review(disposition='risk_accepted')])['release_allowed']
    approval={'decision_ref':'synthetic approval','approved_by':'synthetic owner','approved_on':'2026-12-02'}
    assert evaluate([review(disposition='risk_accepted',owner_approval=approval)])['release_allowed']
    assert not evaluate([review(disposition='risk_accepted',owner_approval={**approval,'approved_on':'2026-12-04'})])['release_allowed']


def test_restore_ledger_replays_later_suppression_and_prevents_reintroduction(prod_store,seeded,tmp_path):
    with prod_store.engine.begin() as c:prod_store.suppress(c,seeded['p'],'private-reason')
    ledger=tmp_path/'ledger.json';receipt=export(prod_store,ledger)
    assert receipt['entries']==1
    assert 'private-reason' not in ledger.read_text() and 'Synthetic Person' not in ledger.read_text()
    assert ledger.stat().st_mode & 0o077==0
    target=Store('sqlite:///'+str(tmp_path/'restored.db'))
    try:
        with pytest.raises(PermissionError):replay(target,ledger,receipt['sha256'])
        with pytest.raises(ValueError):replay(target,ledger,'0'*64,confirm_isolated=True)
        assert replay(target,ledger,receipt['sha256'],confirm_isolated=True)['placeholder_entities']==1
        assert replay(target,ledger,receipt['sha256'],confirm_isolated=True)['placeholder_entities']==0
        with target.engine.begin() as c:
            ident=target.entity(c,'person','synthetic:person','Synthetic Person')
            assert ident==seeded['p'] and target.blocked(c,ident)
            assert c.execute(select(entities.c.label).where(entities.c.id==ident)).scalar_one()=='Suppressed entity'
        older=Store('sqlite:///'+str(tmp_path/'older.db'))
        try:
            next_ledger=tmp_path/'next.json'
            assert export(older,next_ledger,previous=ledger,previous_sha=receipt['sha256'])['entries']==1
            with pytest.raises(FileExistsError):export(older,next_ledger)
        finally:older.engine.dispose()
    finally:target.engine.dispose()
