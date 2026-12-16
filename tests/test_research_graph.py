import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from lead_engine.find_contacts import project, main as finder
from lead_engine.graph import project as network
from lead_engine.research_graph import ResearchGraph, main
from lead_engine.research_index import ResearchIndex
from lead_engine.search_manager import Batch, managed
from lead_engine.store import claims
from test_research_upgrade import COMPANY, DOMAIN, PROFILE

CARD = dict(url='https://example.org/team', html="""
<div><h3>Éva Stone</h3><div class="position">Chief Financial Officer</div></div>
<div hidden><h3>Unseen Person</h3><p>Operations Director</p></div>
<div><h3>Former Person</h3><p>Former Finance Director</p></div>
<p>SENTINEL_NEVER_STORED</p>""")


def graph(tmp_path):
    return ResearchGraph(tmp_path/'private.sqlite', COMPANY, DOMAIN)


def report(*results):
    return project(COMPANY, DOMAIN, [], list(results), dict(status='UNKNOWN'), research=True)


def test_persistent_graph_repeated_retrieval_and_projection(tmp_path):
    g = graph(tmp_path)
    g.collect([CARD], [report(PROFILE)])
    old = g.view()
    assert len(old['people']) == 2 and len(old['claims']) == 3
    assert {p['name'] for p in old['people']} == {'Éva Stone','Ana Green'}
    assert g.hint('finance')=='finance.cfo' and not g.hint('operations')
    with g.store.engine.connect() as c:
        net = network(g.store,c,g.root)
        assert all(p['id'] in net for p in old['people'])
        assert any(e['relation']=='SUPPORTED_BY' for _,_,e in net.edges(data=True))
    def collect(_):
        graph(tmp_path).collect([CARD], [report(PROFILE)])
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(collect, range(6)))
    assert graph(tmp_path).view()==old
    db=tmp_path/'private.sqlite'
    assert db.stat().st_mode & 0o077==0
    assert b'SENTINEL_NEVER_STORED' not in db.read_bytes()
    assert b'Position:' not in db.read_bytes()


def test_channels_and_predictions_are_separate_and_inference_cannot_be_accepted(tmp_path):
    g=graph(tmp_path)
    doc=report(PROFILE)
    doc['rows'][0].update(contact_email_address='ana.green@example.org',email_origin='published',
        email_sources=[CARD['url']], contact_phone_number='+35312345000',phone_sources=[CARD['url']],
        email_hypotheses=[dict(email='agreen@example.org',origin='predicted')])
    g.collect(reports=[doc])
    seen={r['predicate']:r for r in g.view()['claims']}
    assert seen['published_phone']['status']==seen['published_email']['status']=='pending'
    assert seen['email_prediction']['status']=='inferred'
    with g.store.engine.begin() as c, pytest.raises(ValueError):
        g.store.review(c,seen['email_prediction']['id'],'accepted')


def test_same_profile_aliases_role_changes_namesakes_and_variants(tmp_path):
    g=graph(tmp_path)
    base=report(PROFILE)
    def edited(**fields):
        item=deepcopy(base)
        row=item['rows'][0]
        row.update(**fields)
        row['identity_sources']=[row['contact_linkedin_profile_url']]
        return item
    g.collect(reports=[base,edited(contact_first_name='Ána',
        contact_linkedin_profile_url=PROFILE['url']+'/?trk=ignored')])
    assert len(g.view()['people'])==1
    g.collect(reports=[edited(contact_job_title='Managing Director',role_concept='exec.md'),
        edited(contact_linkedin_profile_url='https://linkedin.com/in/other'),
        edited(contact_first_name='Anna'), edited(contact_first_name='Alice')])
    v=g.view()
    assert len(v['people'])==4
    assert {x['reason'] for x in v['review']} >= {'multiple_roles','conflicting_profile_names',
                                                  'different_profiles','possible_variant'}
    other=ResearchGraph(tmp_path/'private.sqlite','Different Corp',DOMAIN)
    assert other.view()['people']==[]
    with pytest.raises(ValueError):
        other.collect(reports=[base])


def test_undated_and_dated_mentions_never_become_contacts(tmp_path):
    g=ResearchGraph(tmp_path/'db','Test Foods',DOMAIN)
    pages=[dict(url='https://example.org/news',html="""
        <h3>Test Foods Appoints Ella Jenkins as Finance Director</h3><span>03 Dec 2021</span>
        <h3>Other Foods Appoints Wrong Person as Finance Director</h3>"""),
        dict(url='https://example.org/news/story',html="""
        Press Release 27 April, 2023
        <strong>Neil Green, Test Foods Chief Financial Officer, said:</strong>""")]
    g.collect(pages)
    roles=[r['value'] for r in g.view()['claims'] if r['predicate']=='employer_mention']
    assert {(x['name'],x['published']) for x in roles}=={('Ella Jenkins','2021-12-03'),('Neil Green','2023-04-27')}
    assert g.hint('finance') is None
    assert not project('Test Foods',DOMAIN,pages,[],dict(status='UNKNOWN'),research=False)['rows']


def test_graph_prioritizes_company_only_query_and_isolated_comparisons(tmp_path):
    g=graph(tmp_path)
    g.collect([CARD])
    index=ResearchIndex(tmp_path/'cache')
    queries=[]
    def fetch(provider,company,domain,job):
        queries.append(job['search_queries'])
        return Batch([PROFILE,dict(PROFILE,url='https://linkedin.com/in/indeterminate',
                                    title='Unrelated role',excerpt='SENTINEL_NEVER_STORED')])
    opts=dict(method='targeted',budget=1,index=index,fetch=fetch,providers=['parallel'],knowledge=g)
    result=managed(COMPANY,DOMAIN,[],**opts)
    assert queries[0][0]=='site:linkedin.com '+COMPANY+' Chief Financial Officer'
    assert 'Stone' not in str(queries)
    assert result['unresolved_profiles']==['https://www.linkedin.com/in/indeterminate']
    g.collect(reports=[result])
    assert len(g.view()['people'])==2
    assert any(r['predicate']=='unresolved_reference' for r in g.view()['claims'])
    assert managed(COMPANY,DOMAIN,[],**opts)['index_hit']
    assert b'SENTINEL_NEVER_STORED' not in (tmp_path/'private.sqlite').read_bytes()
    assert managed(COMPANY,DOMAIN,[],compare=True,**opts)['methodology']['knowledge_role'] is None
    assert 'financial controller' in queries[-1][0]
    with pytest.raises(ValueError):
        managed(COMPANY,DOMAIN,[],providers=['parallel'],index=None,fetch=None,knowledge=g,frozen={})


def test_suppression_review_expiry_and_departure_prevent_reuse(tmp_path):
    for reason in ('suppress','reject','stale','departure'):
        g=graph(tmp_path/reason)
        g.collect([CARD])
        v=g.view()
        role=next(x for x in v['claims'] if x['predicate']=='employer_mention')
        with g.store.engine.begin() as c:
            if reason=='suppress':
                g.store.suppress(c,role['subject'],'opt out')
            elif reason=='reject':
                g.store.review(c,role['id'],'rejected')
            elif reason=='stale':
                stamp=(datetime.now(timezone.utc)-timedelta(days=31)).isoformat()
                c.execute(claims.update().values(observed_at=stamp))
        if reason=='departure':
            g.collect(reports=[dict(report(),manual_review=[dict(name='Éva Stone',
                review='employment_conflict',source=CARD['url'],departure='2023-01-01')])])
        g.collect([CARD])
        assert g.hint('finance') is None
        with g.store.engine.begin() as c:
            g.store.suppress(c,g.root,'opt out')
        with pytest.raises(PermissionError):
            g.view()
        with pytest.raises(PermissionError):
            graph(tmp_path/reason)


def test_no_cross_import_or_partial_commit(tmp_path):
    g=graph(tmp_path)
    for extra in [dict(reference_sha256='private'),dict(search=dict(replay=True)),
                  dict(domain='invalid.org'),dict(predictions=[])]:
        with pytest.raises(ValueError):
            g.collect([CARD],[report(PROFILE),dict(report(),**extra)])
    assert not g.view()['claims']
    with pytest.raises(ValueError):
        g.collect([dict(CARD,url='https://other.example.com/test')])
    index=ResearchIndex(tmp_path/'cache')
    with pytest.raises(ValueError):
        ResearchGraph(index.path,COMPANY,DOMAIN)


def test_finder_and_knowledge_cli(tmp_path,monkeypatch):
    pages=tmp_path/'pages.json'
    pages.write_text(json.dumps([CARD]))
    db=tmp_path/'graph.sqlite'
    out=tmp_path/'result.json'
    monkeypatch.setenv('KLI_KNOWLEDGE_PATH',str(db))
    monkeypatch.setattr('sys.argv',['kw-find-contacts',COMPANY,DOMAIN,str(out),'--pages',str(pages)])
    finder()
    result=json.loads(out.read_text())
    assert result['research_company_id']==graph(tmp_path).root
    dest=tmp_path/'private.json'
    monkeypatch.setattr('sys.argv',['kw-knowledge',COMPANY,DOMAIN,str(dest),'--knowledge',str(db),'--report',str(out)])
    main()
    assert json.loads(dest.read_text())['people'][0]['name']=='Éva Stone'


def test_batch_repeated_collection_and_company_only_input(tmp_path, monkeypatch):
    from lead_engine.collect_research import main as collect
    manifest=tmp_path/'list.json'
    target={'company_name':COMPANY,'company_domain':DOMAIN}
    db=tmp_path/'private.sqlite'
    (tmp_path/(DOMAIN+'.json')).write_text(json.dumps([CARD]))
    def run(label, entries):
        manifest.write_text(json.dumps(entries))
        out=tmp_path/label
        monkeypatch.setattr('sys.argv',['kw-collect',str(manifest),str(out),
                            '--knowledge',str(db),'--pages-dir',str(tmp_path)])
        collect()
        return json.loads((out/'summary.json').read_text())
    for bad in ([dict(target,contact_email_address='private')],[target,target]):
        with pytest.raises(ValueError):
            run('invalid',bad)
    assert not db.exists()
    assert run('first',[target])==run('second',[target])
    assert len(graph(tmp_path).view()['people'])==1
    with pytest.raises(FileExistsError):
        run('first',[target])


def test_batch_uses_prior_role_and_keeps_partial_receipts(tmp_path, monkeypatch):
    from lead_engine.collect_research import main as collect
    from lead_engine.search_sources import Sources
    graph(tmp_path).collect([CARD])
    manifest=tmp_path/'companies.json'
    manifest.write_text(json.dumps([{'company_name':COMPANY,'company_domain':DOMAIN}]))
    out=tmp_path/'batch'
    queries=[]
    def stub(self, provider, company, domain, job):
        queries.append(job['search_queries'][0])
        return Batch([], 'http_429') if provider=='mwmbl' else Batch([PROFILE])
    monkeypatch.setattr(Sources,'__call__',stub)
    monkeypatch.setattr('sys.argv',['kw-collect',str(manifest),str(out),'--knowledge',
        str(tmp_path/'private.sqlite'),'--index',str(tmp_path/'usage.sqlite'),
        '--provider','mwmbl','--provider','parallel','--budget','2'])
    with pytest.raises(SystemExit,match='Partial batch'):
        collect()
    assert len(queries)==2 and all('Chief Financial Officer' in q for q in queries)
    assert json.loads((out/'summary.json').read_text())[0]['failure']=='partial'
    assert len(graph(tmp_path).view()['people'])==2
