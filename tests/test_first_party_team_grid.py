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
