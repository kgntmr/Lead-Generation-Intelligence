"""R05 wave (R04 A1-A7) regressions. Synthetic data only; no live network."""
import json
from datetime import date
import pytest
from sqlalchemy import select
from lead_engine import demand
from lead_engine.store import claims
from lead_engine.corpus import corpus_state
from lead_engine.site_identity import candidate_domains, verify_site, record_website
from lead_engine.discovery_scope import reviewed_websites
from lead_engine.recognition import parse_list, resolve_entries
from lead_engine.evidence_intake import validate
from lead_engine.qualification import assess, assessment_for
from lead_engine.freshness import page_freshness, precedence
from lead_engine.contact_status import obfuscated_email, classify, BudgetedVerifier, status
from lead_engine.cli import main as cli

def snap(store,c,sid='fixture'):
    store.source(c,sid,'Synthetic','https://example.org',True)
    return store.snapshot(c,sid,'f'*64)

# A1 ---------------------------------------------------------------------
def test_a1_corpus_state_empty_then_seeded(prod_store):
    with prod_store.engine.connect() as c:
        s=corpus_state(c)
    assert s['state']=='empty' and s['import_runs']==0 and s['bootstrap_command'].startswith('kw-cro-bootstrap')
    body=demand.LeadRequest(request_key='corpus-empty-1',sectors=['manufacturing'])
    rid=demand.submit(prod_store,'actor',body);demand.step(prod_store,'actor',rid)
    out=demand.status(prod_store,'actor',rid)
    assert out['selection_outcome']=='company_seed_required' and out['corpus']['state']=='empty'
    with prod_store.engine.begin() as c:
        prod_store.entity(c,'legal_entity','CRO:900001','Synthetic Foods Ltd')
        assert corpus_state(c)['state']=='seeded' and corpus_state(c)['bootstrap_command'] is None

def test_a1_cli_corpus(tmp_path,capsys):
    cli(['--db','sqlite:///'+str(tmp_path/'x.db'),'corpus'])
    assert json.loads(capsys.readouterr().out)['state']=='empty'

# A2/A4 ------------------------------------------------------------------
SITE=b'<html><body><h1>Synthetic Precision Engineering</h1><footer>Synthetic Precision Engineering Limited, Unit 4, Collooney, Co. Sligo F91 X2Y3. Registered in Ireland No. 654321</footer></body></html>'
OTHER=b'<html><body><h1>Synthetic Precision Grass Machinery</h1><footer>Company number: 111111. Kilpedder, Wicklow</footer></body></html>'
NAMEONLY=b'<html><body><p>Welcome to Synthetic Precision Engineering.</p></body></html>'

def test_a4_candidate_domains_list_links_first():
    d=candidate_domains('Synthetic Precision Engineering Limited',links=['https://www.synthprec.ie/about'])
    assert d[0]=='synthprec.ie' and 'syntheticprecisionengineering.ie' in d and len(d)<=6

def test_a4_registration_match_verifies():
    r=verify_site([('https://synthprec.ie/',SITE)],'Synthetic Precision Engineering Limited',cro_number='654321')
    assert r['status']=='verified' and r['basis']=='registration'


def test_a4_nested_noscript_cleanup_preserves_visible_registration():
    hidden=b'''<noscript><style>body{display:none}</style>
    <script type="application/ld+json">{"@type":"Organization","identifier":{"propertyID":"CRO","value":"999999"}}</script>
    <noscript>Company number: 888888</noscript></noscript>'''
    visible=b'''<script type="application/ld+json">{"@type":"Organization","identifier":{"propertyID":"CRO","value":"654321"}}</script>'''
    page=b'<html><body>'+hidden+visible+b'</body></html>'
    r=verify_site([('https://synthprec.ie/',page)],'Synthetic Precision Engineering Limited',cro_number='654321')
    assert r['status']=='verified' and r['basis']=='registration'
    # Hidden fallback content is neither matching nor conflicting identity evidence.
    page=b'<html><body>'+hidden+b'</body></html>'
    assert verify_site([('https://synthprec.ie/',page)],'Synthetic Precision Engineering Limited',cro_number='999999')['status']=='unverified'

def test_a4_other_registration_is_conflict_never_promoted():
    r=verify_site([('https://synth.ie/',OTHER)],'Synthetic Precision Engineering Limited',cro_number='654321')
    assert r['status']=='conflict'

def test_a4_name_only_is_not_enough_name_and_address_is_proposed():
    assert verify_site([('https://x.ie/',NAMEONLY)],'Synthetic Precision Engineering Ltd',cro_number='654321')['status']=='unverified'
    r=verify_site([('https://x.ie/',SITE.replace(b'654321',b''))],'Synthetic Precision Engineering Ltd',cro_number='654321',address_tokens=['F91 X2Y3'])
    assert r['status']=='proposed' and r['basis']=='name_and_address'

def test_a4_partial_name_does_not_match_different_company():
    # R03: "Capcon Limited" (roll cages) is not "Capcon Engineering Ltd".
    page=b'<html><body>Capcon Limited, Naas, Co. Kildare</body></html>'
    assert verify_site([('https://capcon.ie/',page)],'Capcon Engineering Ltd',address_tokens=['Naas'])['status']=='unverified'

def test_a4_record_website_feeds_contact_stage_only_when_verified(prod_store):
    with prod_store.engine.begin() as c:
        s=snap(prod_store,c);e=prod_store.entity(c,'legal_entity','CRO:654321','Synthetic Precision Engineering Ltd')
        assert record_website(prod_store,c,e,'synthprec.ie',{'status':'unverified','basis':'name_only','evidence':[]},s) is None
        pending=record_website(prod_store,c,e,'other.ie',{'status':'proposed','basis':'name_and_address','evidence':['https://other.ie/']},s)
        assert reviewed_websites(c,e)==set()
        record_website(prod_store,c,e,'synthprec.ie',verify_site([('https://synthprec.ie/',SITE)],'Synthetic Precision Engineering Ltd',cro_number='654321'),s)
        assert reviewed_websites(c,e)=={'synthprec.ie'}
        assert c.execute(select(claims.c.status).where(claims.c.id==pending)).scalar_one()=='pending'

# A3 ---------------------------------------------------------------------
LIST=b'''<html><body><nav><li>Home</li><li>About</li></nav><main><h2>2026 Winners</h2>
<table><tr><td><a href="https://www.synthprec.ie">Synthetic Precision Engineering</a></td><td>Sligo</td></tr>
<tr><td>Unknown Trading Name Foods</td><td>Cork</td></tr></table><ul><li>Synthetic Foods - Wexford</li></ul></main></body></html>'''

def test_a3_parse_list_and_resolve_unique_only(prod_store):
    entries=parse_list(LIST,'https://awards.example.org/2026')
    names=[e['name'] for e in entries]
    assert 'Synthetic Precision Engineering' in names and 'Home' not in names and 'Synthetic Foods' in names
    assert next(e for e in entries if e['name']=='Synthetic Precision Engineering')['link']=='https://www.synthprec.ie'
    with prod_store.engine.begin() as c:
        s=snap(prod_store,c)
        e=prod_store.entity(c,'legal_entity','CRO:654321','Synthetic Precision Engineering Limited')
        stats,review=resolve_entries(prod_store,c,entries,s,list_id='synthetic-awards',year=2026)
        assert stats['resolved']==1 and stats['identity_review']>=2
        rec=json.loads(c.execute(select(claims.c.value_json).where(claims.c.subject_id==e,claims.c.predicate=='recognition')).scalar_one())
        assert rec['qualification_evidence'] is False
        # Recognition never qualifies.
        assert assessment_for(prod_store,c,e)['status']=='provisional'

# A5 ---------------------------------------------------------------------
GOOD={'source_grade':'press_stated_fy','source_url':'https://news.example.org/a','turnover_eur':16800000,'period_end':'2024-12-31','employees_min':100,'employees_max':120,'headcount_date':'2026-01-01','scope':'legal_entity','employee_scope':'legal_entity','country':'IE','sector':'manufacturing'}

def test_a5_vendor_estimates_rejected():
    with pytest.raises(ValueError,match='Vendor'):validate({**GOOD,'source_grade':'vendor_estimate'})
    with pytest.raises(ValueError):validate({**GOOD,'source_grade':'linkedin'})
    with pytest.raises(ValueError,match='period_end'):validate({k:v for k,v in GOOD.items() if k!='period_end'})
    assert validate(GOOD)['turnover_eur']==16800000

def test_a5_turnover_unavailable_reason_codes(prod_store):
    rec={'source_grade':'company_statement','source_url':'https://co.example.org/','turnover_unavailable':'unlimited_no_accounts','country':'IE','sector':'manufacturing'}
    validate(rec)
    with pytest.raises(ValueError):validate({**rec,'turnover_eur':1})
    assert assess(rec)==('provisional',['turnover unavailable: unlimited company files no accounts'])
    with prod_store.engine.begin() as c:
        s=snap(prod_store,c);e=prod_store.entity(c,'legal_entity','CRO:1','Synthetic Ltd')
        assert assessment_for(prod_store,c,e)['reason_codes']==['no_accepted_evidence']
        cl=prod_store.claim(c,e,'qualification_evidence',rec,s,'row 1');prod_store.review(c,cl,'accepted')
        assert assessment_for(prod_store,c,e)['reason_codes']==['unlimited_no_accounts']

def test_a5_strict_qualified_rule_unchanged():
    assert assess({**GOOD,'reviewed':True},as_of=date(2026,6,1))[0]=='qualified'
    assert assess({**GOOD,'reviewed':True,'turnover_eur':4_900_000},as_of=date(2026,6,1))[0]=='ineligible'

# A6 ---------------------------------------------------------------------
def test_a6_freshness_basis_order():
    t=date(2026,12,13)
    assert page_freshness(b'<meta property="article:published_time" content="2026-04-28T10:00:00Z">',t)=={'date':'2026-04-28','basis':'published'}
    assert page_freshness(b'<p>News 8 Oct 2026</p><p>22 July 2025</p><p>&copy; 2026 Co</p>',t)['basis']=='dated_news'
    assert page_freshness(b'<p>News 8 October 2026</p>',t)['date']=='2026-10-08'
    assert page_freshness(b'<footer>Copyright 2019 - 2026 Synthetic</footer>',t)=={'date':'2026-01-01','basis':'copyright_year'}
    assert page_freshness(b'<p>About us</p>',t)['basis']=='undated'

def test_a6_first_party_beats_aggregator():
    obs=[{'url':'https://aggregator.example.com/x','date':'2026-11-01'},{'url':'https://www.synthprec.ie/team','date':'2025-01-01'},{'url':'https://press.example.org','date':None}]
    assert precedence(obs,{'synthprec.ie'})[0]['url'].startswith('https://www.synthprec.ie') and len(precedence(obs,{'synthprec.ie'}))==3

# A7 ---------------------------------------------------------------------
def test_a7_obfuscation_detected_not_decoded():
    raw=b'<a href="/cdn-cgi/l/email-protection#6b0205">[email&#160;protected]</a>'
    assert obfuscated_email(raw) and classify(obfuscated=True)=={'address_origin':'unknown','value':None,'reason':'obfuscated_on_site'}

def test_a7_inference_needs_two_named_examples():
    assert classify(inferred='a.b@x.ie',inferred_examples=['rory.duff'])['address_origin']=='unknown'
    assert classify(inferred='a.b@x.ie',inferred_examples=['rory.duff','declan.keane'])['label']=='INFERRED'
    assert classify(inferred='a.b@x.ie',inferred_examples=['rory.duff'],channel='info@x.ie')['address_origin']=='company_channel'

def test_a7_verifier_zero_budget_is_not_checked_and_never_called():
    calls=[]
    v=BudgetedVerifier('vendor',check=lambda a:calls.append(a) or {'status':'valid'},paid_eur_max=0,eur_per_check=0.01)
    out=status('jane.doe@example.ie',origin='published',verifier=v)
    assert out['mailbox_status']=='not_checked' and out['verified'] is False and not calls

def test_a7_verifier_cap_enforced_and_inferred_never_sent():
    calls=[]
    v=BudgetedVerifier('vendor',check=lambda a:calls.append(a) or {'status':'valid','mailbox_check':True,'catch_all':False},paid_eur_max=0.02,eur_per_check=0.01,max_checks=150)
    assert status('a@example.ie',origin='inferred',verifier=v)['mailbox_status']=='not_checked' and not calls
    assert status('a@example.ie',origin='published',verifier=v)['verified'] is True
    status('b@example.ie',origin='published',verifier=v)
    assert status('c@example.ie',origin='published',verifier=v)['mailbox_status']=='not_checked' and len(calls)==2

def test_cli_recognition_and_website_commands(tmp_path,capsys):
    db='sqlite:///'+str(tmp_path/'c.db')
    from lead_engine.store import Store
    st=Store(db)
    with st.engine.begin() as c:
        st.source(c,'awards','Synthetic awards','https://awards.example.org',True)
        e=st.entity(c,'legal_entity','CRO:654321','Synthetic Precision Engineering Limited')
    (tmp_path/'list.html').write_bytes(LIST);(tmp_path/'index.html').write_bytes(SITE)
    cli(['--db',db,'recognition-import','awards',str(tmp_path/'list.html'),'https://awards.example.org/2026','--list-id','synthetic','--year','2026'])
    assert json.loads(capsys.readouterr().out)['resolved']==1
    cli(['--db',db,'resolve-website',e,'awards','synthprec.ie',str(tmp_path/'index.html')])
    out=json.loads(capsys.readouterr().out)
    assert out['status']=='verified' and out['claim_id']
    with st.engine.connect() as c:assert reviewed_websites(c,e)=={'synthprec.ie'}
