from pathlib import Path
import json
import pytest
from lead_engine.contact_benchmark import sha, read_json
from lead_engine.domain_mx import interpret
from lead_engine.office_lines import directory_candidates, office_line
from lead_engine.profile_recovery import profiles, recover, run

company='Example Foods Ltd'
account={'company_name':company,'company_domain':'example.org','id':'a'*24}
url='https://linkedin.com/in/synthetic-12345678'
profile=dict(title='Áine O’Brian FCA - Finance Director',url=url,
             excerpt='Position: Example Foods Limited Finance Director  2023-01-01 Ireland')


def test_conflicting_positions_and_wrong_employers():
    assert profiles([profile],company)[0]['name']=='Áine O’Brian'
    for title in ('Assistant Finance Director','Interim Finance Director','Former Finance Director',
                  'Finance Director Assistant','Finance Director 2099-01-01','Finance Director 2020-01-01 2021-01-01'):
        assert not profiles([dict(profile,excerpt='Position: Example Foods '+title)],company)
    assert not profiles([profile],'Example Foods USA')
    assert not profiles([dict(profile,title='Áine O.')],company)
    assert not profiles([dict(profile,url='https://example.org/in/other')],company)
    assert not profiles([profile,dict(profile,url=url+'1')],company)
    assert not profiles([profile,dict(profile,excerpt='Position: Example Foods CEO')],company)


def test_published_vs_format_only_and_no_unscoped_channels():
    first=dict(url='https://example.org/team',excerpt='Áine O’Brian — Finance Director: aine.obrian@example.org')
    row=recover(account,[],[profile,first],'MX_PRESENT')['rows'][0]
    assert row['contact_email_address']=='aine.obrian@example.org'
    assert not row['email_hypotheses'] and row['mailbox']=='NOT_CHECKED'
    report=dict(url='https://prospeo.io/a',excerpt='email format john.doe@example.org')
    wrong=dict(first,url='https://example.org.other.org/team')
    row=recover(account,[],[profile,wrong,report],'MX_PRESENT')['rows'][0]
    assert not row['contact_email_address']
    assert row['email_hypotheses'][0]['email']=='aine.obrian@example.org'
    assert row['review']=='pending'
    assert not recover(account,[],[profile,report],'NO_MAIL_SERVICE')['rows'][0]['email_hypotheses']
    assert not recover(account,[],[profile],'MX_PRESENT')['rows'][0]['email_hypotheses']


def test_shared_or_mobile_line_abstains():
    text='#### Mary Jones\nCFO\nDirect line: +353 1 234 5678'
    pages=[dict(url='https://example.org/team',excerpt=text)]
    assert directory_candidates(pages)[0]['phone']=='+35312345678'
    pages.append(dict(pages[0],excerpt=text.replace('Mary Jones','Ann Jones')))
    assert not directory_candidates(pages)
    for block in ['Direct dial: 087 123 4567','Reception: 01 234 5678','Fax direct: 01 234 5678',
                  'Direct: 01 234 5678; Direct: 01 234 5679']:
        assert not office_line(block)
    assert office_line('Direct line: 01 234 5678 ext 55')=='+35312345678 ext 55'


def test_mx_validation():
    q=dict(name='example.org.',type=15)
    data=dict(Status=0,TC=False,Question=[q],Answer=[dict(q,data='10 mx.example.org.')])
    assert interpret('example.org',data)=='MX_PRESENT'
    assert interpret('elsewhere.org',data)=='UNKNOWN'
    assert interpret('example.org',dict(data,TC=True))=='UNKNOWN'
    assert interpret('example.org',dict(data,Answer=[]))=='UNKNOWN'
    assert interpret('example.org',dict(data,Answer=[dict(q,data='0 .')]))=='NO_MAIL_SERVICE'


def test_replay_never_accepts_contact_answers_and_keeps_misses(tmp_path):
    p=tmp_path/'inputs.json'
    pages=tmp_path/'pages.json'
    pages.write_text('{}')
    out=tmp_path/'results.json'
    params=(p,pages,tmp_path,pages,out,'a'*40)
    def write(item):
        p.write_text(json.dumps({'items':[item],'reference_sha256':'test'}))
    write(dict(account,contact_email_address='private'))
    with pytest.raises(ValueError):run(*params)
    write(account)
    run(*params)
    assert read_json(out)['predictions'][0]['rows']==[]
    assert read_json(out.with_suffix('.freeze.json'))['predictions_sha256']==sha(out)
    with pytest.raises(FileExistsError):run(*params)


def test_official_directory_binds_only_same_person_on_own_domain():
    doc=dict(url='https://example.org/team',excerpt="""## Sarah Smith
Finance Director
[Email](mailto:sarah.smith@example.org)
## Kevin Jones
Managing Director
[Email](mailto:sarah.smith@example.org)""")
    rows=recover(account,[],[doc],'MX_PRESENT')['rows']
    assert len(rows)==1 and rows[0]['contact_email_address']=='sarah.smith@example.org'
    assert rows[0]['contact_linkedin_profile_url']==''
    assert not recover(account,[],[dict(doc,url='https://other.example.org/team')],'UNKNOWN')['rows']


def test_shared_profile_name_with_conflicting_role_is_not_merged():
    doc=dict(url='https://example.org/team',excerpt='## Áine O’Brian\nManaging Director\n[Email](mailto:aine.obrian@example.org)')
    assert not recover(account,[],[profile,doc],'MX_PRESENT')['rows']


def test_flat_directories_stop_at_new_person_or_department():
    snippet="""Our team
Mary Jones
Managing Director
[Email](mailto:mary.jones@example.org)
Sarah Smith
Finance Director
Kevin Green
Finance Manager
[Email](mailto:sarah.smith@example.org)
**Paula Watson** CFO
[PW](mailto:pw@example.org)
Ann Bloggs
Sales Director
General enquiries
[Email](mailto:ann.bloggs@example.org)"""
    rows=recover(account,[],[dict(url='https://example.org/staff',excerpt=snippet)],'UNKNOWN')['rows']
    assert {r['contact_email_address'] for r in rows}=={'mary.jones@example.org','pw@example.org'}


def test_planner_refuses_leakage_and_does_not_send_ids(tmp_path):
    from lead_engine.research_plan import prepare
    with pytest.raises(ValueError):
        prepare([dict(account,contact_first_name='Secret')],tmp_path)
    assert not (tmp_path/'inputs.json').exists()
    prepare([{'company_domain':'example.org','company_name':'Synthetic Ltd'}],tmp_path)
    ident=read_json(tmp_path/'inputs.json')['items'][0]['id']
    plan=read_json(tmp_path/'queries.json')[ident]
    assert len(plan)==7 and plan[-1]['conditional']
    assert all(ident not in json.dumps(job) for job in plan)


def test_inline_contact_requires_matching_label_domain_and_target():
    snippet='Managing Director:\nWilliam James - [will@example.org](mailto:will@example.org)'
    doc=dict(url='https://example.org/staff',excerpt=snippet)
    rows=recover(account,[],[doc],'MX_PRESENT')['rows']
    assert [r['contact_email_address'] for r in rows]==['will@example.org']
    for changed in (snippet.replace('mailto:will','mailto:jack'),
                    snippet.replace('example.org','unknown.org'),
                    snippet.replace('will@','jobs@'),
                    snippet.replace('Managing','Former Managing'),
                    snippet+'\n'+snippet.replace('James','Taylor')):
        assert not recover(account,[],[dict(doc,excerpt=changed)],'MX_PRESENT')['rows']


def test_office_directory_goes_through_person_ranking_and_suppresses_shared_numbers():
    page=dict(url='https://example.org/about',excerpt='## Mary Jones\nCFO\nDirect line: 01 234 5678')
    row=recover(account,[page],[],'UNKNOWN')['rows'][0]
    assert row['contact_phone_number']=='+35312345678'
    assert row['phone_sources']==[page['url']]
    other=dict(page,excerpt=page['excerpt'].replace('Mary Jones','Ann Jones').replace('CFO','Assistant'))
    assert not recover(account,[page,other],[],'UNKNOWN')['rows']
    assert not recover(account,[dict(page,url='https://fake.org/team')],[],'UNKNOWN')['rows']


def test_html_directory_can_run_without_external_search():
    page=dict(url='https://example.org/team',html="""
        <h3>Mary Jones</h3><div>Finance Director</div>
        <a href="mailto:mary.jones@example.org">Email</a>
        <div hidden><h3>Linda Brown</h3><div>Managing Director</div>linda@example.org</div>
    """)
    rows=recover(account,[page],[],'UNKNOWN')['rows']
    assert [r['contact_email_address'] for r in rows]==['mary.jones@example.org']
