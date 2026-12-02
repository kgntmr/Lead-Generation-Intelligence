from datetime import timedelta
import io,json
import pytest
from sqlalchemy import select
from lead_engine.contact_queue import register,run_request
from lead_engine.contact_export import project_company
from lead_engine.contact_review import accept
from lead_engine.contact_documents import parse_visible
from lead_engine.discovery_scope import validate,in_scope,crawl,permitted_links
from lead_engine.production_store import utcnow,fetch_reservations
from lead_engine.store import claims,entities, sources
from test_contact_v05 import fixture

ROBOTS=b'User-agent: *\nDisallow: /team/private\nDisallow: /team/blocked*\n'
SEED=b'<h1>Our leadership team</h1><a href="/team/directors">Directors</a><a href="/team/private">Team private</a><a href="/team/blocked-list">Management</a><a href="https://elsewhere.example.org/team">Team</a><a href="/outside/team">Team</a>'
TEAM=b'<h1>Our leadership team</h1><div class="team-card"><h3>Synthetic Contact</h3><p class="role">CFO</p><a href="mailto:synthetic.contact@example.org">Work email</a><a href="https://www.linkedin.com/in/synthetic-contact">Profile</a><p>Direct line: +353 1 234 5678</p></div>'
THIRD=b'<h1>Industry appointments</h1><table><tr><td>Another Example</td><td>Finance Director</td><td>Synthetic Industrial Foods Ltd</td></tr><tr><td>Wrong Example</td><td>CFO</td><td>Unrelated Company Ltd</td></tr></table>'

def approval(company,sid,url,scope,version=1):
    return {'company_id':company,'source_id':sid,'url':url,'approved_by':'synthetic operator',
        'licence':'fixture','purpose':'professional business contact research',
        'expires_at':(utcnow()+timedelta(days=7)).isoformat(),'allowed_fields':['role','profile','email','phone'],
        'domain':'example.org','permission_ref':'synthetic scope and terms review','version':version,'scope':scope}

def test_multisource_scope_and_provenance(prod_store,seeded):
    store=prod_store;company,ident,old,body=fixture(store,seeded)
    scope={'publisher_kind':'first_party','paths':['/team'],'max_documents':5}
    register(store,approval(company,'synthetic-prof-page','https://example.org/team',scope,2))
    register(store,approval(company,'synthetic-trade-press','https://trade.example.net/news',{'publisher_kind':'third_party','paths':['/news'],'max_documents':1}))
    payloads={'https://example.org/robots.txt':ROBOTS,'https://example.org/team':SEED,'https://example.org/team/directors':TEAM,
        'https://trade.example.net/robots.txt':b'User-agent: *\nDisallow:\n','https://trade.example.net/news':THIRD}
    calls=[]
    def fetcher(p,_):
        calls.append(p['url'])
        assert p['url'] in payloads
        return payloads[p['url']],{}
    r=run_request(store,ident,fetcher=fetcher)
    assert r['jobs']=={'completed':2} and r['documents_researched']==3
    assert r['state']=='partial' and r['document_failures']==2 and r['candidate_observations']==2
    assert r['live_discovery'] is False
    assert set(calls)==set(payloads)
    with store.engine.connect() as c:
        pending=list(c.execute(select(claims).where(claims.c.object_id==company,claims.c.status=='pending')).mappings())
        assert len(pending)==5
        assert {r['origin_family'] for r in pending}=={'example.org','trade.example.net'}
        assert len(list(c.execute(select(fetch_reservations))))==5
        assert project_company(store,c,company,body,ident)[0]['contact_display_name']==''
    for field in ('works_at','professional_profile','professional_email_candidate','professional_phone'):
        for row in pending:
            if row['predicate']==field:accept(store,row['id'],'synthetic reviewer')
    with store.engine.connect() as c:
        people=project_company(store,c,company,body,ident)
        assert len(people)==2
        contact=next(x for x in people if x['contact_display_name']=='Synthetic Contact')
        assert contact['contact_email_address']=='synthetic.contact@example.org'
        assert contact['contact_phone_number']=='+35312345678'
        assert contact['contact_linkedin_profile_url']=='https://www.linkedin.com/in/synthetic-contact'
        assert json.loads(contact['field_evidence_refs'])['contact_email_address']['url']=='https://example.org/team/directors'
    # New approval is narrower. Existing off-scope document claims cannot be exported.
    register(store,approval(company,'synthetic-prof-page','https://example.org/team',{'publisher_kind':'first_party','paths':['/team'],'max_documents':1},3))
    # A max-document budget changes future collection only, not previously allowed paths.
    with store.engine.connect() as c:
        assert len(project_company(store,c,company,body,ident))==2

def test_scope_negative_controls():
    scope=validate('https://example.org/team',{'publisher_kind':'first_party','paths':['/team'],'max_documents':5},'example.org')
    for url in ('https://example.org/teamwork','https://evil.example.org/team','https://example.org/team/../private','https://example.org/team/%2e%2e/private','https://example.org/team?q=test','https://example.org/team/login','https://www.linkedin.com/in/example'):
        assert not in_scope('https://example.org/team',scope,url)
    with pytest.raises(PermissionError):validate('https://trade.example.net/news',None,'example.org')
    with pytest.raises(PermissionError):validate('https://example.org/team',{'publisher_kind':'first_party','paths':['/'],'max_documents':5},'example.org')
    calls=[]
    def get(url):
        calls.append(url);return b'User-agent: *\nDisallow: /team\n',{}
    with pytest.raises(PermissionError):crawl('https://example.org/team',scope,get)
    assert calls==['https://example.org/robots.txt']

def test_document_negative_controls():
    assert not parse_visible(TEAM,'example.org','Synthetic Industrial Foods Ltd',['finance.cfo'],first_party=False)
    mobile=TEAM.replace(b'+353 1 234 5678',b'+353 87 123 4567')
    assert parse_visible(mobile,'example.org','Synthetic Industrial Foods Ltd',['finance.cfo'],first_party=True)[0]['phone'] is None
    wrong=TEAM.replace(b'CFO',b'Former CFO')
    assert not parse_visible(wrong,'example.org','Synthetic Industrial Foods Ltd',['finance.cfo'],first_party=True)
    records=parse_visible(THIRD,'example.org','Synthetic Industrial Foods Ltd',['finance.director','finance.cfo'])
    assert [r['name'] for r in records]==['Another Example']
    assert records[0]['email'] is None

def minimal_pdf(text):
    # Synthetic text PDF with a correct xref; no external fixture or dependency.
    stream=('BT /F1 12 Tf 25 700 Td ('+text+') Tj ET').encode('ascii')
    objs=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    buf=io.BytesIO();buf.write(b'%PDF-1.4\n');offsets=[]
    for i,obj in enumerate(objs,1):
        offsets.append(buf.tell());buf.write(str(i).encode()+b' 0 obj\n'+obj+b'\nendobj\n')
    xref=buf.tell();buf.write(b'xref\n0 6\n0000000000 65535 f \n')
    for pos in offsets:buf.write(f'{pos:010d} 00000 n \n'.encode())
    buf.write(f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode());return buf.getvalue()

def test_real_text_pdf_extraction():
    raw=minimal_pdf('Synthetic Contact | CFO | Synthetic Industrial Foods Ltd')
    rows=parse_visible(raw,'example.org','Synthetic Industrial Foods Ltd',['finance.cfo'])
    assert len(rows)==1 and rows[0]['name']=='Synthetic Contact' and rows[0]['locator'].startswith('page 1')
    assert not parse_visible(raw,'example.org','Other Company Ltd',['finance.cfo'])
