"""Read frozen OpenLeads and DataForge results without importing their runtimes."""
from collections import defaultdict
from .contact_benchmark import read_json, sha
from .email_patterns import business_email, variants
from .research_evidence import person_key


def consensus(folder, inputs, pages):
    """Only agreement on the same employer, name, title and address is eligible."""
    engines = {}
    domains = {item['id']:item['company_domain'] for item in read_json(inputs)['items']}
    for engine in ('openleads','dataforge'):
        path = folder / engine / (engine+'.json')
        receipt = read_json(path.with_suffix('.freeze.json'))
        data = read_json(path)
        if (receipt['predictions_sha256'] != sha(path) or data['mode'] != 'offline_'+engine
                or data['commit'] != receipt['commit'] or data['input_sha256'] != sha(inputs)
                or data['corpus_sha256'] != sha(pages)):
            raise ValueError('Adapter input or freeze mismatch')
        records = {}
        for entry in data['predictions']:
            for row in entry['rows']:
                domain = row['company_domain']
                if domains.get(entry['id']) != domain:
                    raise ValueError('Adapter employer mismatch')
                address = business_email(row['contact_email_address'],domain)
                first, last = row['contact_first_name'], row['contact_last_name']
                if not address or address.split('@')[0] not in variants(first,last).values():
                    continue
                name = first+' '+last
                title = row['contact_job_title']
                key = (entry['id'], domain, person_key(name), title.casefold(), address)
                records[key] = (name,title,address)
        engines[engine] = records
    by_id = defaultdict(list)
    for key in sorted(engines['openleads'].keys() & engines['dataforge'].keys()):
        by_id[key[0]].append(engines['openleads'][key])
    return by_id


def supported_records(records, directories, roles, clean_name):
    """Require the original name, role and address together on a first-party page."""
    for name,title,email in records:
        if clean_name(name) != name or title.casefold() not in roles:
            continue
        for doc in directories:
            text = ' '.join(doc['excerpt'].lower().split())
            start = text.find(name.lower())
            block = text[start:start+200] if start >= 0 else ''
            if title.lower() not in block or email not in block:
                continue
            yield dict(name=name,title=title,concept=roles[title.casefold()],url='',site_email=email,
                       site_source=doc['url'],rank=100,evidence=name+' — '+title,start='',
                       adapters=['openleads','dataforge'])
            break
