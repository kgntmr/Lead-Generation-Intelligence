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


# Stable batch IDs refer to expanded_jobs. Keep the original order as a control.
METHODS = {
    'baseline': (2, 0, 1, 8, 9),
    'targeted': (2, 0, 1, 5, 4),
    'focused': (2, 0, 5, 4, 9),
    'balanced': (2, 1, 5, 4, 9),
}
PLAN_VERSION = 'company-search-2'


def search_plan(company, domain, method='baseline', function='finance', *, reviewed=()):
    if method not in METHODS or function not in {'finance','operations','it','executive'}:
        raise ValueError('Unknown search method or target function')
    jobs = expanded_jobs(company, domain)
    if function != 'finance':
        short = jobs[0]['search_queries'][0].removesuffix(' financial controller')
        titles = {'operations': ['operations director', 'operations manager', 'COO'],
                  'it': ['IT director', 'IT manager', 'CIO'],
                  'executive': ['chief executive', 'managing director', 'CEO']}[function]
        jobs[0].update(purpose='current '+function+' leaders',
                       search_queries=[short+' '+title+' Ireland' for title in titles])
        jobs[5].update(purpose='current '+function+' role corroboration',
                       search_queries=['site:linkedin.com '+short+' '+t for t in titles])
    if reviewed:
        alias = reviewed[0]
        if not re.fullmatch(r"[\w &.,'’()-]{2,100}",alias):
            raise ValueError('Invalid reviewed company name')
        batch = 5 if 5 in METHODS[method] else 0
        title = dict(finance='finance director',operations='operations director',
                     it='IT director',executive='CEO')[function]
        jobs[batch]['search_queries'][-1] = 'site:linkedin.com '+alias+' '+title
    return [dict(batch=i, objective=f"Find {jobs[i]['purpose']} for {company} ({domain}), Ireland. "
                 "Use public employer pages and professional profile references.",
                 search_queries=jobs[i]['search_queries']) for i in METHODS[method]]


if __name__=='__main__':
    main()
