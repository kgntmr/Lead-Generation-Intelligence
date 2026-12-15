"""Plan bounded public research from company-only inputs, without contact answers."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from .contact_benchmark import write_private
from .mail_routing import valid_domain


def jobs(company,domain):
    # No person, email candidate, or evaluator identifier in a search query.
    short=re.split(r' - |,',company)[0]
    short=re.sub(r' (?:ltd\.?|limited)$','',short,flags=re.I)
    short=' '.join(re.findall(r"[\w&.'’-]+",short)[:4])
    if not short or '@' in company or '://' in company:
        raise ValueError('Expected company name')
    queries=[
        [short+' financial controller',short+' finance director',short+' CFO Ireland'],
        [short+' managing director',short+' operations director',short+' IT manager'],
        [f'site:{domain} meet team email',f'site:{domain} director contact email',short+' sales director email'],
        [f'site:{domain} staff email direct',f'site:{domain} sales manager contact',f'site:{domain} team email filetype:pdf'],
        [short+' corporate email format',domain+' email format',short+' email pattern Ireland'],
        ['site:linkedin.com '+short+' finance manager','site:linkedin.com '+short+' head finance',short+' CFO Ireland'],
        [short+' email format rocketreach',short+' email format prospeo',domain+' email pattern contactout'],
    ]
    purposes=['current finance leaders','current executive and operations leaders',
              'named company contacts','public business directory records','corporate naming conventions',
              'current finance role corroboration','additional naming convention evidence']
    return [dict(batch=i,company=company,domain=domain,purpose=purposes[i],
                 search_queries=q,max_results=10,conditional=i==6) for i,q in enumerate(queries)]


def prepare(rows,dest,*,expanded=False):
    if not isinstance(rows,list) or not 1<=len(rows)<=100:
        raise ValueError('Expected 1–100 companies')
    hosts=set()
    items=[]
    plan={}
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'company_name','company_domain'}:
            raise ValueError('Only company name and domain are accepted')
        host=valid_domain(row['company_domain'])
        name=row['company_name']
        if not host or host in hosts or not isinstance(name,str) or not 1<=len(name.strip())<=200:
            raise ValueError('Invalid or repeated company')
        hosts.add(host)
        ident=hashlib.sha256(host.encode()).hexdigest()[:24]
        plan[ident]=(expanded_jobs if expanded else jobs)(name,host)
        items.append(dict(id=ident,company_name=name,company_domain=host))
    write_private(dest/'inputs.json',dict(items=items,reference_sha256='company-only'))
    write_private(dest/'queries.json',plan)
    write_private(dest/'domains.json',sorted(hosts))
    (dest/'discovery').mkdir(mode=0o700,exist_ok=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('companies',type=Path)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--expanded',action='store_true')
    args=parser.parse_args()
    prepare(json.loads(args.companies.read_text()),args.directory,expanded=args.expanded)





def expanded_jobs(company, domain):
    """Additional replay queries. Live research selects five jobs across both plans."""
    basic = jobs(company, domain)
    name = basic[0]['search_queries'][0].removesuffix(' financial controller')
    short = ' '.join(name.split()[:3])
    extras = [
        ('finance and controller profiles', [short+' accountant Ireland', short+' financial controller Ireland',
                                              'site:linkedin.com '+short+' finance']),
        ('trade directories, news and published PDF records', [short+' trade directory contacts',
                                                               short+' news appointments', short+' email filetype:pdf']),
        ('public employer address conventions', [domain+' email format', short+' staff contact email',
                                                 domain+' employee email examples']),
        ('named finance and operations contacts', [short+' financial controller email',
                                                    domain+' finance director email', short+' staff directory']),
    ]
    alt = ' '.join(re.sub(r' (?:ltd\.?|limited)$','',company.split(' - ')[-1],flags=re.I).split()[:3])
    extras.extend([
        ('alternate trading name profiles', ['site:linkedin.com '+alt+' controller',alt+' financial director',alt+' finance head']),
        ('alternate employer publications', [alt+' contact email',alt+' manager directory',alt+' staff email filetype:pdf']),
    ])
    return basic + [dict(batch=i,company=company,domain=domain,purpose=purpose,
                         search_queries=queries,max_results=10,conditional=True)
                    for i,(purpose,queries) in enumerate(extras,7)]


if __name__=='__main__':
    main()
