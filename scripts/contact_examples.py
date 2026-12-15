"""Small synthetic parser checks. No live people, no provider benchmark claims."""
import csv
import json
from pathlib import Path
import sys
from lead_engine import contact_benchmark as bench


def prepare(root):
    root.mkdir(mode=0o700,parents=True,exist_ok=False)
    bodies=[]
    references=[]
    for i,layout in enumerate(('card','jsonld','table','inline','plain','profile','telephone',
                               'switchboard','testimonial','wrong_company','former','missing')):
        domain=f'fixture{i}.example.org'
        name='Sarah Jones'
        company=f'Fixture {i} Ltd'
        email=f'sarah.jones@{domain}'
        profile=f'https://www.linkedin.com/in/synthetic-fixture-{i}'
        tel='+35312345678'
        role='Finance Director'
        person={'@type':'Person','name':name,'jobTitle':role,'email':email,'worksFor':{'name':company}}
        card=f'<h3>{name}</h3><p>{role}</p>'
        link=f'<a href="mailto:{email}">Email</a>'
        content={
            'card':f'<article>{card}{link}</article>',
            'jsonld':f'<script type="application/ld+json">{json.dumps(person)}</script>',
            'table':f'<table><tr><td>{name}</td><td>{role}</td><td>{company}</td><td>{link}</td></tr></table>',
            'inline':f'<li>{name} — {role} {link}</li>',
            'plain':f'<div>{card}{link}</div>',
            'profile':f'<article>{card}<a href="{profile}">Profile</a></article>',
            'telephone':f'<article>{card}<span>Direct line: {tel}</span></article>',
            'switchboard':f'<footer>Reception: {tel} info@{domain}</footer>',
            'testimonial':f'<h2>Testimonials</h2><article>{card}{link}</article>',
            'wrong_company':f'<article>{card}<span class="employer">Other Ltd</span>{link}</article>',
            'former':f'<article>{card}<p>Retired last year</p>{link}</article>',
            'missing':'',
        }[layout]
        html='<html><h1>Our Team</h1>'+content+'</html>'
        bodies.append([] if layout=='missing' else [dict(url=f'https://{domain}/team',html=html)])
        row=dict(company_domain=domain,company_name=company)
        if i<7 or layout=='missing':
            row.update(contact_first_name='Sarah',contact_last_name='Jones',contact_job_title=role)
            if layout=='profile':
                row['contact_linkedin_profile_url']=profile
            elif layout=='telephone':
                row['contact_phone_number']=tel
            else:
                row['contact_email_address']=email
        references.append(row)
    ref=root/'synthetic.csv'
    with ref.open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=bench.ORIGINAL)
        writer.writeheader()
        writer.writerows(references)
    bench.prepare(ref,root/'inputs.json',root/'labels.json')
    ids=[r['id'] for r in bench.read_json(root/'inputs.json')['items']]
    bench.write_private(root/'pages.json',dict(zip(ids,bodies,strict=True)))


if __name__=='__main__':
    prepare(Path(sys.argv[1]))
