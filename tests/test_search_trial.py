"""Company-only controls and review boundaries. Synthetic people only."""
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from lead_engine.contact_benchmark import read_json, sha
from lead_engine.contact_export import project_company
from lead_engine.contact_queue import run_request
from lead_engine.find_contacts import find
from lead_engine.office_lines import directory_candidates, suppress_shared
from lead_engine.profile_recovery import clean_name, recover
from lead_engine.reacher_evidence import interpret
from lead_engine.research_index import ResearchIndex
from lead_engine.research_plan import METHODS, prepare, search_plan
from lead_engine.search_trial import compare, run
from lead_engine.store import claims
from test_contact_v05 import fixture

COMPANY='Synthetic Textiles'
DOMAIN='example.org'
CO={'company_name':COMPANY, 'company_domain':DOMAIN}
ITEM=dict(CO,id='a'*24)
ROUTING={'status':'MX_PRESENT','mailbox':'NOT_CHECKED'}


def profile(name='Nina Sample',role='CFO',headline=True):
    return dict(url='https://linkedin.com/in/'+name.lower().replace(' ','-'),
                title=name+(' - '+role if headline else ''),
                excerpt=f'Position: Synthetic Textiles Ltd {role} 2023-01-02\nSENTINEL')


def test_shared_trials_preserve_budgets_and_rank_order():
    calls=[]
    def fetch(method, job):
        calls.append(job['batch'])
        return ([profile()] if job['batch']==5 else []),None
    result=compare(COMPANY,DOMAIN,fetch,ROUTING,offset=1)
    assert calls==[2,0,1,5,4,9,8]
    assert len(result['ledger'])==7
    assert METHODS['baseline']==(2,0,1,8,9)
    assert all(len(set(v))==5 for v in METHODS.values())
    assert not result['methods']['baseline']['rows']
    assert len(result['methods']['targeted']['rows'])==1
    assert 'SENTINEL' not in json.dumps(result)
    assert 'Nina' not in json.dumps(result['ledger'])
    assert 'IT manager' in str(search_plan(COMPANY,DOMAIN,'targeted','it'))
    with pytest.raises(ValueError):
        search_plan(COMPANY,DOMAIN,'unknown')


def test_failed_pair_disallows_claiming_a_winner(tmp_path,monkeypatch):
    companies=[CO,dict(company_name='Synthetic Mill',company_domain='example.net')]
    prepare(companies,tmp_path,expanded=True)
    calls=[]
    def fake(name,domain,i,**kw):
        calls.append(domain)
        return compare(name,domain,lambda method,job:([], 'http_429' if job['batch']==5 else None),ROUTING)
    monkeypatch.setattr('lead_engine.search_trial.live',fake)
    report=run(tmp_path/'inputs.json',tmp_path/'report.json','a'*40)
    assert calls==[DOMAIN]
    assert [r['failure'] for r in report['results']]==['http_429','stopped']
    assert all(not e['methods'] for e in report['results'])
    assert all(m['companies']==2 and m['completed']==0 for m in report['coverage'].values())


def test_trial_checks_all_inputs_before_fetch_and_freezes_missing_batches(tmp_path,monkeypatch):
    prepare([CO],tmp_path)
    src=tmp_path/'inputs.json'
    out=tmp_path/'trial.json'
    cohort=read_json(src)
    mx=tmp_path/'mx.json'
    mx.write_text('{}')
    disc=tmp_path/'discovery'
    report=run(src,out,'a'*40,discovery=disc,mx=mx)
    assert report['results'][0]['failure']=='missing_batch'
    assert read_json(out.with_suffix('.freeze.json'))['predictions_sha256']==sha(out)
    with pytest.raises(ValueError):
        run(src,out,'a'*40,discovery=disc,mx=mx)
    cohort['items'][0]['contact_email_address']='private@example.org'
    src.write_text(json.dumps(cohort))
    monkeypatch.setattr('lead_engine.search_trial.live',lambda *a,**k: pytest.fail('unvalidated search'))
    with pytest.raises(ValueError):
        run(src,tmp_path/'other.json','b'*40)


def test_different_methods_and_functions_do_not_share_cache(tmp_path):
    class Source:
        failure=None
        def _search(self,query,project):
            return [profile(),profile('Fiona Example','IT Director')]
        def summary(self):
            return dict(completed=5,failure=None)
    def get(**opts):
        return find(COMPANY,DOMAIN,[],locator=Source(),index=ResearchIndex(tmp_path/'i'),**opts)
    assert get()['rows'][0]['role_concept']=='finance.cfo'
    assert get()['index_hit']
    assert not get(method='targeted')['index_hit']
    other=get(method='targeted',function='it')
    assert not other['index_hit'] and other['rows'][0]['role_concept']=='it.director'
    assert len(other['methodology']['runs'])==5


def test_strict_filter_before_limit_and_conflict_veto():
    missing=[profile(n,headline=False) for n in ('Anne Sample','Max Example','Joe Synthetic')]
    fourth=profile('Tina Sample','Managing Director')
    def results(rows):
        return recover(ITEM,[],rows,'UNKNOWN',shortlist=True)
    found=results(missing+[fourth])
    assert found['withheld_without_headline']==3
    assert found['rows'][0]['contact_first_name']=='Tina'
    support=dict(url='https://trade.example.net/news/panel',title='',
                 excerpt='Synthetic Textiles CFO Anne Sample')
    row=results(missing+[support])['rows'][0]
    assert row['selection_basis']=='corroborated_position' and row['review']=='pending'
    conflict=dict(missing[0],title='Anne Sample - CFO at Elsewhere')
    assert not results(missing+[support,conflict])['rows']
    assert not results(missing+[dict(support,excerpt='Synthetic Textiles former CFO Anne Sample')])['rows']
    assert clean_name('O’Neill, Áine FCPA')=='Áine O’Neill'
    assert clean_name('Jan van den Berg (ACCA, CIMA)')=='Jan van den Berg'


def test_official_link_and_two_named_examples_outrank_templates():
    doc=dict(url='https://example.org/staff',html="""
        <h3>Nina Sample</h3><div>CFO</div><a href="https://linkedin.com/in/nina-sample">LinkedIn</a>
        <h3>Tina Carter</h3><div>Sales Advisor</div><p>tcarter@example.org</p>
        <h3>John Example</h3><div>Sales Advisor</div><p>jexample@example.org</p>""")
    templates=[dict(url='https://'+host+'/pattern',title='',excerpt='Format john.doe@example.org')
               for host in ('prospeo.io','rocketreach.co','contactout.com','leadiq.com')]
    row=recover(ITEM,[doc],templates,'MX_PRESENT',shortlist=True)['rows'][0]
    assert row['selection_basis']=='employer_profile'
    assert row['email_hypotheses'][0]['email']=='nsample@example.org'
    assert not row['contact_email_address']
    assert not recover(ITEM,[doc],templates,'UNKNOWN',infer=False)['rows'][0]['email_hypotheses']


def test_shared_base_number_across_extensions():
    pages=[dict(url='https://example.org/team',excerpt=f'## {n} Sample\nCFO\nDDI: 01 234 5678 ext {i}')
           for i,n in enumerate(['Fiona','John'],11)]
    assert not directory_candidates(pages)
    people=[dict(name=n,phone='+35312345678 ext '+str(i)) for i,n in enumerate(['Fiona','John'],11)]
    suppress_shared(people,'')
    assert all(p['phone'] is None for p in people)


@pytest.mark.parametrize('address,risk,deliverable,catchall,expected',[
    ('active@office.test','safe',True,False,'PROVIDER_REPORTED_VALID'),
    ('missing@office.test','invalid',False,False,'REPORTED_INVALID'),
    ('active@catchall.test','risky',True,True,'CATCH_ALL')])
def test_controlled_reacher_01111(address,risk,deliverable,catchall,expected):
    # Fields consumed from local, network-isolated Reacher backend tests.
    data=dict(input=address,is_reachable=risk,syntax=dict(is_valid_syntax=True),
              mx=dict(accepts_mail=True),misc=dict(is_disposable=False,is_role_account=False),
              smtp=dict(can_connect_smtp=True,is_catch_all=catchall,is_deliverable=deliverable,
                        is_disabled=False,has_full_inbox=False))
    rc=dict(result=data,checked_at=datetime.now(timezone.utc).isoformat())
    assert interpret(address,rc,'MX_PRESENT')==expected
    assert interpret(address,rc,'UNKNOWN')=='INCONCLUSIVE'


@pytest.mark.parametrize('enabled',[True,False])
def test_first_party_worker_shadow_is_counts_only(prod_store,seeded,monkeypatch,enabled):
    monkeypatch.setenv('KW_CONTACT_SHADOW',str(int(enabled)))
    company,ident,_,body=fixture(prod_store,seeded)
    accepted=select(claims.c.id).where(claims.c.object_id==company,claims.c.status=='accepted')
    with prod_store.engine.connect() as c:
        before=set(c.execute(accepted).scalars())
    html=b'<h1>Our team</h1><h3>Nina Sample</h3><p>CFO</p><p>nina.sample@example.org</p>'
    result=run_request(prod_store,ident,fetcher=lambda *_:(html,{}))
    assert result['state']=='completed'
    diag=result['collection_diagnostics']
    assert ('contact_shadow' in diag)==enabled
    if enabled:
        assert diag['contact_shadow']['shortlisted']==1
        assert 'Nina' not in json.dumps(diag)
    with prod_store.engine.connect() as c:
        assert set(c.execute(accepted).scalars())==before
        assert not project_company(prod_store,c,company,body,ident)[0]['contact_display_name']


def test_shadow_skips_suppressed_or_out_of_scope_people():
    from lead_engine.contact_shadow import measure
    pages=[('https://example.org/team', b'<h2>Nina Sample</h2><p>CFO</p><p>nina.sample@example.org</p>')]
    m=dict(person_id=None,department=[],seniority=[],domain=DOMAIN,title_ids=['finance.cfo'],
           match_mode='equivalent',custom_titles=[])
    fields={'role','profile','email','phone'}
    args=(COMPANY,pages,[],lambda name,role:True)
    assert measure(m,fields,True,*args)['shortlisted']==0
    assert measure(m,fields,False,*args) is None
    assert measure(m,fields-{'profile'},True,*args) is None
    assert measure(dict(m,person_id='restricted'),fields,True,*args) is None


def test_exploratory_balanced_plan_reuses_existing_batches():
    assert METHODS['balanced']==(2,1,5,4,9)
    assert set().union(*METHODS.values())=={0,1,2,4,5,8,9}
    for offset in range(4):
        result=compare(COMPANY,DOMAIN,lambda method,job:([],None),ROUTING,offset=offset)
        assert len(result['ledger'])==7
        assert set(result['methods'])==set(METHODS)


def test_sweep_is_a_projection_only_and_includes_exact_controls():
    from lead_engine.search_trial import strategies, summarize
    def fetch(method, job):
        return ([profile()] if job['batch']==5 else []),None
    original=compare(COMPANY,DOMAIN,fetch,ROUTING)
    trial=compare(COMPANY,DOMAIN,fetch,ROUTING,sweep=True)
    assert len(trial['ledger'])==7
    assert len(trial['methods'])==len(set(strategies(True).values()))==21
    assert len(summarize([trial],sweep=True))==21
    for name in METHODS:
        assert trial['methods'][name]==original['methods'][name]
