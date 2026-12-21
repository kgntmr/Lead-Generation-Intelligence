"""Existing evidence and authorised verification history, no new collection."""
import json
from datetime import date, datetime, timedelta, timezone
from fastapi.testclient import TestClient
import pytest
import httpx
from sqlalchemy import select
from lead_engine import sales_store as s,market_research_store as market,studio_p2,studio_p3,studio_web as web,acquisition
from lead_engine.local_reacher import assess,history
from lead_engine.production_store import verification_results
from test_sales_workspace import headers
from test_studio_web import seed,approval
from test_studio_p2_456 import claim
from test_local_reacher import database,SECRET,MX,valid

def test_coverage_freshness_and_no_contact_values(app,auth,prod_store,monkeypatch):
    seed(prod_store);approval(monkeypatch);today=date.today()
    with prod_store.engine.begin() as c:
        for i in ('p1','p2','p3','p4','p5','p6'):
            c.execute(market.nodes.insert().values(id=i,version=34,kind='research_person',label='Synthetic '+i,title='',payload_json='{}'))
            claim(c,'role-'+i,i,'company-a','candidate_role',kind='research_role',value={'reported':'Finance Director'})
        def contact(cid,pid,predicate,value,**kwargs):
            v={'reported':value,'checked':today.isoformat(),'review_due':(today+timedelta(days=10)).isoformat(),'as_of':'unknown','basis':'observed'}|kwargs
            claim(c,cid,pid,'company-a',predicate,value=v,basis=v['basis'])
        contact('current','p1','reported_work_email','synthetic@example.org')
        contact('old','p1','reported_work_email','old@example.org',checked=(today-timedelta(days=31)).isoformat())
        contact('old-other','p1','reported_work_email','old2@example.org',checked=(today-timedelta(days=31)).isoformat())
        contact('historical','p2','reported_work_email','history@example.org',basis='historical')
        contact('review','p3','reported_work_email','review@example.org')
        contact('unknown','p4','reported_work_email','info@example.org')
        contact('restricted','p5','reported_work_email','private@example.org',caveat='personal email')
        contact('blocked','p6','reported_work_email','blocked@example.org')
        contact('mobile','p3','listed_mobile','+353851234567')
        c.execute(s.blocks.insert().values(id='p6',kind='graph_suppression',at=today.isoformat()))
        c.execute(s.imports.insert().values(version=34,digest='b'*64,imported_at=today.isoformat(),reconciled_at=today.isoformat(),counts_json='{}'))
        c.execute(s.accounts.insert().values(id='company-a',label='Synthetic company-a',profile_json='{}',fingerprint='c'*64,source_version=34,active=True,approved=False,updated_at=today.isoformat()))
        c.execute(s.contacts.insert().values(id='direct-current',account_id='company-a',person_id='p1',name='Synthetic',title='Finance Director',channel='email',value='synthetic@example.org',evidence_json=json.dumps({'contact_claim_id':'current'}),expires_on=(today+timedelta(days=1)).isoformat(),fingerprint='d'*64,source_version=34,active=True,approved=False))
        ctx=studio_p2.graph_context(c,'company-a',34)['contact_evidence_coverage']
        assert ctx['email']=={'current_projected':1,'review_required':1,'stale':1,'historical':1,'unresolved':1}
        assert ctx['mobile']['review_required']==1
    def fetch(p,*args,**kwargs):
        return (b'User-agent: *\nDisallow:' if p['url'].endswith('/robots.txt') else b'<main><p>We employ 45 people.</p></main>'),{}
    monkeypatch.setattr(acquisition,'fetch',fetch)
    monkeypatch.setattr(web.time,'sleep',lambda delay:None)
    client=TestClient(app);h=headers(auth)
    body={'provider':'public_web','mode':'web','request_key':'p3-coverage-test','limit':1}
    assert client.post('/v1/sales/studio/runs',headers=h,json=body).status_code==200
    r=client.get('/v1/sales/studio/runs',headers=h).json()['items'][0]['result']['companies'][0]['graph_context']
    assert r['contact_evidence_coverage']==ctx
    assert '@example.org' not in json.dumps(r) and '+353' not in json.dumps(r)
    with prod_store.engine.begin() as c:c.execute(s.blocks.insert().values(id='p1',kind='graph_suppression',at=today.isoformat()))
    r=client.get('/v1/sales/studio/runs',headers=h).json()['items'][0]['result']['companies'][0]['graph_context']
    assert r['contact_evidence_coverage']['email']['current_projected']==0
    assert r['contact_evidence_coverage']['email']['stale']==0

def test_local_history_reuses_authorized_receipts(database,monkeypatch):
    store,cid,guess,person=database
    result=assess(store,cid,SECRET,resolver=MX(),transport=httpx.MockTransport(lambda req:httpx.Response(200,stream=httpx.ByteStream(json.dumps(valid()).encode()))))
    assert result['mailbox']=='PROVIDER_REPORTED_VALID'
    monkeypatch.setattr('lead_engine.local_reacher._post',lambda *a,**kw:pytest.fail('No dispatch'))
    monkeypatch.setattr('lead_engine.local_reacher.check',lambda *a,**kw:pytest.fail('No DNS'))
    report=history(store,cid)
    assert report['receipts'][0]['mailbox']=='PROVIDER_REPORTED_VALID'
    assert report['local_result']=='NOT_CURRENTLY_CHECKED' and not report['delivery_confirmed']
    assert '@' not in json.dumps(report) and SECRET not in json.dumps(report)
    with pytest.raises(PermissionError):history(store,guess)
    with store.engine.begin() as c:store.suppress(c,person,'test')
    with pytest.raises(PermissionError):history(store,cid)

@pytest.mark.parametrize('status',['PROVIDER_REPORTED_VALID','REPORTED_INVALID','CATCH_ALL','INCONCLUSIVE'])
def test_history_expiry_and_portable_report(status,tmp_path,monkeypatch):
    now=datetime.now(timezone.utc)
    def receipt(checked,mode):
        return {'provider':'reacher-local' if mode=='local' else 'reacher-local-fixture','mode':mode,'mailbox':status,
                'independent':False,'checked_at':checked.isoformat(),'expires_at':(checked+timedelta(days=1)).isoformat()}
    data=[receipt(now-timedelta(days=2),'local'),receipt(now-timedelta(minutes=1),'contract')]
    past=studio_p3.history_report(data,now=now)
    assert past['local_result']=='NOT_CURRENTLY_CHECKED' and past['review_required']
    current=studio_p3.history_report(data+[receipt(now-timedelta(seconds=1),'local')],now=now)
    assert current['local_result']==status and current['review_required']==(status!='PROVIDER_REPORTED_VALID')
    assert current['receipts'][0]['freshness']=='current' and current['receipts'][-1]['freshness']=='stale'
    assert not current['delivery_confirmed'] and not current['ownership_confirmed']
    with pytest.raises(ValueError):studio_p3.history_report([data[0]|{'address':'synthetic@example.org'}],now=now)
    from lead_engine.studio_portable import main
    path=tmp_path/'history.json';path.write_text(json.dumps(current))
    output=tmp_path/'review.json'
    monkeypatch.setattr('sys.argv',['studio','reacher-history',str(path),str(output)])
    main()
    out=json.loads(output.read_text())
    assert out['source']=='operator_supplied_local_history' and out['local_result']==status and len(out['receipts'])==3
