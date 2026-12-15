from datetime import datetime, timezone, timedelta
import json
import pytest
from lead_engine.contact_documents import parse_visible
from lead_engine.office_lines import directory_candidates, suppress_shared
from lead_engine.profile_recovery import recover, profiles
from lead_engine.find_contacts import find
from lead_engine.research_index import ResearchIndex
from lead_engine.research_plan import expanded_jobs
from lead_engine.reacher_evidence import interpret, attach

DOMAIN='example.org'
COMPANY='O’Neil & Mills Limited'
ITEM=dict(company_name=COMPANY, company_domain=DOMAIN, id='d'*24)
PROFILE=dict(url='https://ie.linkedin.com/in/ana-green-0123456', title='Ana Green (ACCA) - Finance Director',
             excerpt="Position: O'Neil and Mills Ltd Finance Director 2020-03-01")
TEAM=dict(url='https://example.org/staff',title='Team',excerpt='## Ana Green\nFinance Director\nana.green@example.org')


def test_company_name_and_date_filtering():
    assert profiles([PROFILE],COMPANY)[0]['name']=='Ana Green'
    assert profiles([PROFILE],'Example Industries trading as O’Neil & Mills')
    for ending in [' 2019–2022',' resigned',' 2024-01-01']:
        assert not profiles([dict(PROFILE,excerpt=PROFILE['excerpt']+ending)],COMPANY)
    assert not profiles([PROFILE],'Mills')
    assert not profiles([dict(PROFILE,title='Ana Green - Former CFO')],COMPANY)


def test_publisher_dedup_and_identity_rank():
    media=dict(url='https://trade.example.net/news/finance',title='',
               excerpt='O’Neil & Mills Ltd Finance Director Ana Green joins panel.')
    rows=recover(ITEM,[TEAM],[PROFILE,media,dict(media,url='https://trade.example.net/copy')],'MX_PRESENT')['rows']
    assert len(rows)==1 and rows[0]['publisher_count']==3
    assert rows[0]['evidence_score']>recover(ITEM,[],[PROFILE],'UNKNOWN')['rows'][0]['evidence_score']
    assert rows[0]['source_kinds']==['employer','news','profile']


def test_non_target_directory_patterns_stay_inferred():
    team=dict(TEAM,excerpt='John Tan\nSales Advisor\njtan@example.org\nEva Long\nSales Advisor\nelong@example.org')
    row=recover(ITEM,[team],[PROFILE],'MX_PRESENT')['rows'][0]
    assert not row['contact_email_address']
    assert row['email_hypotheses'][0]['email']=='agreen@example.org'
    assert not recover(ITEM,[team],[PROFILE],'NO_MAIL_SERVICE')['rows'][0]['email_hypotheses']
    repeated=dict(team,excerpt='John Tan\nSales Advisor\njtan@example.org\n'*4)
    assert not recover(ITEM,[repeated],[PROFILE],'UNKNOWN')['rows'][0]['email_hypotheses']


def test_independent_public_address_does_not_promote():
    other=dict(url='https://example.net/list', title='Ana Green',excerpt='ana.green@example.org')
    row=recover(ITEM,[],[PROFILE,other],'MX_PRESENT')['rows'][0]
    assert row['email_hypotheses'][0]['basis']=='public_address_name_match'
    assert not row['contact_email_address'] and row['review']=='pending'


def test_index_reuse_no_snippets_ttl_and_scope(tmp_path):
    class Search:
        failure=None
        calls=0
        def _search(self,inputs,project):
            self.calls+=1
            return [dict(TEAM,excerpt=TEAM['excerpt']+'\nPRIVATE_SENTINEL')]
        def summary(self):
            return {'failure': self.failure,'completed':5}
    clock=[100]
    idx=ResearchIndex(tmp_path/'index.sqlite',clock=lambda:clock[0],ttl=30)
    search=Search()
    def get(**opts):return find(COMPANY,DOMAIN,[],locator=search,index=idx,**opts)
    assert not get()['index_hit']
    assert get()['index_hit'] and search.calls==5
    assert b'PRIVATE_SENTINEL' not in idx.path.read_bytes()
    assert not get(research=True)['index_hit']
    clock[0]+=31
    assert not get()['index_hit'] and search.calls==15
    clock[0]+=31
    search.failure='http_429'
    assert not get()['index_hit'] and not get()['index_hit']
    assert all(len(job['search_queries'])==3 for job in expanded_jobs(COMPANY,DOMAIN))


def test_switchboard_veto_and_production_heading_parser():
    people=[dict(name='Ana Green',phone='+35312345678')]
    suppress_shared(people,'Reception: 01 234 5678')
    assert not people[0]['phone']
    assert not directory_candidates([dict(TEAM,excerpt='Reception: 01 234 5678\n## Ana Green\nCFO\nDDI: 01 234 5678')])
    html=b'<h1>Our Team</h1><h3>Finance Director:</h3><p>Ana Green - <a href="mailto:ana.green@example.org">ana.green@example.org</a></p>'
    assert parse_visible(html,DOMAIN,COMPANY,['finance.director'],first_party=True)[0]['email']=='ana.green@example.org'
    assert not parse_visible(html,DOMAIN,COMPANY,['finance.director'],first_party=False)


def test_reacher_contract_and_origin():
    addr='ana.green@example.org'
    now=datetime.now(timezone.utc)
    smtp=dict(can_connect_smtp=True,is_catch_all=False,is_deliverable=True,has_full_inbox=False,is_disabled=False)
    data=dict(input=addr,is_reachable='safe',smtp=smtp,syntax=dict(is_valid_syntax=True),
              mx=dict(accepts_mail=True),misc=dict(is_disposable=False,is_role_account=False))
    rc=dict(result=data,checked_at=now.isoformat())
    def check(receipt=rc):return interpret(addr,receipt,'MX_PRESENT',now=now)
    assert check()=='PROVIDER_REPORTED_VALID'
    assert check(dict(rc,checked_at=(now-timedelta(days=31)).isoformat()))=='INCONCLUSIVE'
    assert check(dict(rc,result=dict(data,input='other@example.org')))=='INCONCLUSIVE'
    assert check(dict(rc,result=dict(data,smtp={})))=='INCONCLUSIVE'
    assert interpret(addr,rc,'NO_MAIL_SERVICE')=='INCONCLUSIVE'
    report=find(COMPANY,DOMAIN,[dict(url=TEAM['url'],excerpt=TEAM['excerpt'])])
    report['rows'][0]['routing']='MX_PRESENT'
    smtp['is_catch_all']=True
    attach(report,[rc])
    assert report['rows'][0]['mailbox']=='CATCH_ALL'
    assert report['rows'][0]['review']=='pending'
    with pytest.raises(ValueError):attach(report,[rc,rc])
    smtp.update(is_catch_all=False,is_deliverable=False)
    data['is_reachable']='invalid'
    attach(report,[rc])
    assert not report['rows']


def test_sse_keeps_unicode_separators_in_json_and_handles_split_utf8():
    from lead_engine.free_site_search import _event_lines
    body='data: '+json.dumps({'text':'first\u2028second\u2029third\x85last'},ensure_ascii=False)
    class Stream:
        def iter_bytes(self):
            for b in (body+'\r\n\r\n').encode():
                yield bytes([b])
    assert list(_event_lines(Stream()))==[body,'']


def test_table_evidence_and_disagreeing_mailto():
    doc=dict(TEAM,excerpt='| John Tan | [johnt@example.org](mailto:johnt@example.org) |\n'
                          '| Eva Lowe | [eval@example.org](mailto:eval@example.org) |')
    r=recover(ITEM,[doc],[PROFILE],'MX_PRESENT')['rows'][0]
    assert r['email_hypotheses'][0]['email']=='anag@example.org'
    bad=dict(doc,excerpt=doc['excerpt'].replace('mailto:eval','mailto:alex'))
    assert not recover(ITEM,[bad],[PROFILE],'MX_PRESENT')['rows'][0]['email_hypotheses']
    assert not recover(ITEM,[TEAM],[PROFILE],'DOMAIN_NOT_FOUND')['rows'][0]['contact_email_address']


def test_extended_title_keeps_reported_specialty():
    entry=dict(PROFILE,title='Ana Green',excerpt=PROFILE['excerpt'].replace('Finance Director','Director of Finance Services'))
    assert profiles([entry], COMPANY)[0]['title']=='Director of Finance Services'


def test_frozen_component_agreement_and_tamper_detection(tmp_path):
    from lead_engine.contact_benchmark import freeze, sha, write_private
    from lead_engine.research_adapters import consensus
    inputs=tmp_path/'inputs.json'
    pages=tmp_path/'pages.json'
    write_private(inputs,{'items':[ITEM]})
    write_private(pages,{ITEM['id']:[TEAM]})
    for engine in ('openleads','dataforge'):
        path=tmp_path/engine/(engine+'.json')
        row=dict(company_domain=DOMAIN,contact_first_name='Ana',contact_last_name='Green',
                 contact_job_title='Finance Director',contact_email_address='ana.green@example.org')
        write_private(path,dict(commit='1'*40,mode='offline_'+engine,input_sha256=sha(inputs),
                                reference_sha256='synthetic',corpus_sha256=sha(pages),
                                predictions=[dict(id=ITEM['id'],rows=[row])]))
        freeze(path,path.with_suffix('.freeze.json'))
    matches=consensus(tmp_path,inputs,pages)
    assert len(matches[ITEM['id']])==1
    r=recover(ITEM,[TEAM],[],'MX_PRESENT',adapter_records=matches[ITEM['id']])['rows'][0]
    assert set(r['adapters'])=={'openleads','dataforge'} and r['review']=='pending'
    path.write_text(path.read_text()+' ')
    with pytest.raises(ValueError):consensus(tmp_path,inputs,pages)


def test_frozen_synthetic_regression_without_labels_in_runner(tmp_path):
    from lead_engine.contact_benchmark import read_json,sha,write_private
    from lead_engine.profile_recovery import run
    from lead_engine.research_plan import prepare
    companies=[dict(company_name=COMPANY, company_domain=DOMAIN),
               dict(company_name='Unrelated Foods',company_domain='example.net')]
    prepare(companies,tmp_path,expanded=True)
    inputs=tmp_path/'inputs.json'
    ids=[row['id'] for row in read_json(inputs)['items']]
    assert len(read_json(tmp_path/'queries.json')[ids[0]])==13
    write_private(tmp_path/'pages.json',{})
    write_private(tmp_path/'mx.json',{})
    for i,ident in enumerate(ids):
        write_private(tmp_path/'discovery'/f'{ident}-8.json',[PROFILE,TEAM])
    out=tmp_path/'predictions.json'
    run(inputs,tmp_path/'pages.json',tmp_path/'discovery',tmp_path/'mx.json',out,'1'*40)
    assert read_json(out.with_suffix('.freeze.json'))['predictions_sha256']==sha(out)
    result=read_json(out)['predictions']
    assert [len(entry['rows']) for entry in result]==[1,0]
    row=result[0]['rows'][0]
    assert row['contact_email_address']=='ana.green@example.org'
    assert row['contact_linkedin_profile_url'].endswith('/ana-green-0123456')
    assert row['mailbox']=='NOT_CHECKED'
