"""First-party leadership grids built from plain div cards.

Synthetic copy of a real "Our People" page layout that the extractor missed:
page heading h1, grid titled at h4, cards are div.member with the name in
div.name > span (not a heading), role in span.position, an unlabelled phone
and a mailto link (empty on the first card).
"""
from lead_engine.contact_documents import parse_visible

COMPANY='Synthetic Industrial Foods Ltd'

def card(name,role,email):
    return (f'<div class="small-12 medium-6 large-4 columns member">'
        f'<figure><div><img src="/people/x.jpg" alt="{name}"></div></figure>'
        f'<div class="name"><span>{name} </span></div><span class="position">{role}</span><p></p>'
        f'<span class="phone">+353 (0)1 000 0000</span><a class="mailto" href="mailto:{email}">{email}</a></div>')

def page(h1='Our People',grid='Senior Leadership Team',cards=None):
    cards=cards or [card('Synthetic Alpha','Chairman',''),
        card('Synthetic Beta','Chief Executive Officer','beta@example.org'),
        card('Synthetic Gamma','Chief Financial Officer','gamma@example.org'),
        card('Synthetic Delta','Technical Manager','delta@example.org')]
    return (f'<html><body><aside><h4>Awards</h4></aside><div class="main-content"><h1>{h1}</h1>'
        f'<p>Intro about the company.</p><section class="members"><h4 class="orange-border">{grid}</h4>'
        f'<div class="row">{"".join(cards)}</div></section></div></body></html>').encode()

def test_div_grid_leadership_cards_are_extracted_with_their_own_email():
    rows=parse_visible(page(),'example.org',COMPANY,['exec.ceo','finance.cfo'],first_party=True)
    got={(r['name'],r['title'],r['email']) for r in rows}
    assert got=={('Synthetic Beta','Chief Executive Officer','beta@example.org'),
        ('Synthetic Gamma','Chief Financial Officer','gamma@example.org')}
    assert all(r['locator'].startswith('HTML professional card') for r in rows)
    # Unlabelled numbers stay unattributed, as for every other layout.
    assert all(r['phone'] is None for r in rows)

def test_section_heading_alone_gives_leadership_context():
    rows=parse_visible(page(h1='About us'),'example.org',COMPANY,['finance.cfo'],first_party=True)
    assert [(r['name'],r['email']) for r in rows]==[('Synthetic Gamma','gamma@example.org')]

def test_div_grid_negative_controls():
    # Not a reviewed first-party page: no implicit employer.
    assert not parse_visible(page(),'example.org',COMPANY,['finance.cfo'],first_party=False)
    # No leadership heading anywhere: cards without an employer field are not attributed.
    assert not parse_visible(page(h1='News',grid='Latest awards'),'example.org',COMPANY,['finance.cfo'],first_party=True)
    # A card with two names is ambiguous and skipped.
    two=card('Synthetic Gamma','Chief Financial Officer','gamma@example.org').replace(
        '<span class="position">','<div class="name"><span>Other Person</span></div><span class="position">')
    assert not parse_visible(page(cards=[two]),'example.org',COMPANY,['finance.cfo'],first_party=True)
    # Email on another domain is not a business email for this company.
    off=card('Synthetic Gamma','Chief Financial Officer','gamma@elsewhere.example.net')
    rows=parse_visible(page(cards=[off]),'example.org',COMPANY,['finance.cfo'],first_party=True)
    assert [(r['name'],r['email']) for r in rows]==[('Synthetic Gamma',None)]


def test_member_scope_and_negative_sections():
    html="""<h1>Our team</h1>
    <div><h3>Sarah Jones</h3><p>Finance Director</p><a href="mailto:sarah@example.org">Email</a></div>
    <ul><li>Kevin Green — CFO <a href="mailto:kevin@example.org">Email</a></li></ul>
    <h2>Testimonials</h2><article><h3>Peter Baker</h3><p>CFO</p></article>
    <h2>Customers</h2><li>Jenny Brown — CFO</li>""".encode()
    args=(html,'example.org',COMPANY,['finance.director','finance.cfo'])
    assert not parse_visible(*args,first_party=False)
    got=parse_visible(*args,first_party=True)
    assert {(r['name'],r['email']) for r in got}=={('Sarah Jones','sarah@example.org'),('Kevin Green','kevin@example.org')}


def test_adjacent_heading_stops_before_other_staff_and_unrelated_bios():
    html=b"""<h1>Our team</h1>
    <h2>Sarah Jones</h2><p>CFO</p>
    <p><a href="mailto:sarah@example.org"></a></p>
    <p><a href="https://linkedin.com/in/synthetic-jones"></a></p>
    <h2>Jane Smith</h2><p>CFO</p>
    <h2>Sam Davis</h2><p>Marketing</p><a href="mailto:sam@example.org"></a>
    <h5>Tom Day</h5><h6>CFO</h6><p>Tom leads finance.</p><a href="mailto:sam@example.org">Contact Sam</a>
    <h5>Clare King</h5><h6>CFO</h6><hr><p>Clare leads finance.</p><a href="mailto:clare@example.org">Contact Clare</a>"""
    args=(html,'example.org',COMPANY,['finance.cfo'])
    assert not parse_visible(*args,first_party=False)
    got=parse_visible(*args,first_party=True)
    assert [(r['name'],r['email']) for r in got]==[('Sarah Jones','sarah@example.org'),('Clare King','clare@example.org')]
    assert got[0]['linkedin']=='https://www.linkedin.com/in/synthetic-jones'
