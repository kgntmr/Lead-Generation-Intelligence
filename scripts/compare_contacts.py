"""Offline component comparison. Third-party checkouts are evaluator-only."""
import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from lead_engine import contact_benchmark as bench
from lead_engine.titles import CONCEPTS, match_title

ENGINES = ('kli', 'openleads', 'dataforge')
CHANNELS = ('contact_email_address', 'contact_phone_number', 'contact_linkedin_profile_url')


def offline(event, args):
    if event.startswith(('socket.connect', 'socket.getaddrinfo', 'socket.sendto',
                         'subprocess.Popen', 'os.system')):
        raise PermissionError('Network and child processes disabled for replay')


def extract(engine, html, url, domain, company):
    if engine == 'kli':
        from lead_engine.contact_pages import parse_people
        from lead_engine.contact_documents import parse_visible
        args = (html.encode(), domain, company, list(CONCEPTS))
        return parse_people(*args) + parse_visible(*args, first_party=True)
    if engine == 'openleads':
        from openleads.discover.people import extract_people
        from openleads.emails.groundtruth import extract_emails
        from openleads.emails.permute import candidate_emails
        addresses = set(extract_emails(html, domain))
        people = extract_people(html)
        for person in people:
            hits = addresses.intersection(candidate_emails(person['name'], domain))
            person['email'] = next(iter(hits)) if len(hits) == 1 else None
        return people
    if engine != 'dataforge':
        raise ValueError('Unknown engine')
    from forge.contacts.finder import brand_label, match_person, _on_domain
    from forge.contacts.page import parse_page
    from forge.contacts.people import extract_people
    from forge.tools.web_scraper import AsyncWebScraper, keep_business_emails, _EMAIL_RE
    # Plain published addresses only. Do not invoke the decoder or contact servers.
    parser = AsyncWebScraper(max_concurrent=1)
    plain = parser._extract_mailto(html) | set(_EMAIL_RE.findall(html)) | parser._extract_jsonld_emails(html)
    addresses = keep_business_emails(plain, domain)
    rows = []
    for person in extract_people(parse_page(html, url), brand=brand_label(domain)):
        hits = {e for e in addresses if _on_domain(e,domain) and match_person(person.name, e)}
        rows.append(dict(name=person.name, title=person.title,
                         email=next(iter(hits)) if len(hits) == 1 else None))
    return rows


def replay(engine, inputs, pages, out, commit):
    cohort = bench.read_json(inputs)
    corpus = bench.read_json(pages)
    ids = [r['id'] for r in cohort['items']]
    if len(set(ids)) != len(ids) or set(corpus) - set(ids):
        raise ValueError('Unexpected cohort IDs')
    predictions = []
    for item in cohort['items']:
        if set(item) != {'id', 'company_domain', 'company_name'}:
            raise ValueError('Use company-only benchmark inputs')
        domain = item['company_domain']
        docs = corpus.get(item['id'], [])
        if len(docs) > 8:
            raise ValueError('Maximum eight pages per company')
        rows = []
        for doc in docs:
            link = urlsplit(doc['url'])
            if (set(doc) != {'url','html'} or link.scheme != 'https' or
                    (link.hostname or '').removeprefix('www.') != domain or
                    link.username is not None or link.port not in (443,None) or
                    len(doc['html'].encode()) > 2_000_000):
                raise ValueError('Expected bounded first-party HTML')
            for person in extract(engine, doc['html'], doc['url'], domain, item['company_name']):
                if not match_title(person['title'], list(CONCEPTS)):
                    continue
                parts = person['name'].strip().split(maxsplit=1)
                if len(parts) != 2:
                    continue
                email = person.get('email') or ''
                if email.casefold() not in doc['html'].casefold():
                    email = ''
                row = dict(company_domain=domain, contact_first_name=parts[0],
                           contact_last_name=parts[1], contact_job_title=person['title'],
                           contact_email_address=email, contact_phone_number=person.get('phone') or '',
                           contact_linkedin_profile_url=person.get('linkedin') or '')
                if row not in rows:
                    rows.append(row)
        predictions.append(dict(id=item['id'], rows=rows[:3], pages=len(docs)))
    dest = out / (engine+'.json')
    bench.write_private(dest, dict(input_sha256=bench.sha(inputs), corpus_sha256=bench.sha(pages),
        reference_sha256=cohort['reference_sha256'], commit=commit, mode='offline_'+engine,
        predictions=predictions))
    bench.freeze(dest, out / (engine+'.freeze.json'))


def score(out, labels):
    # All arms must be frozen against identical inputs before opening any labels.
    arms = {}
    for engine in ENGINES:
        path = out / (engine+'.json')
        receipt = bench.read_json(out / (engine+'.freeze.json'))
        if bench.sha(path) != receipt['predictions_sha256']:
            raise ValueError('Prediction changed after freeze')
        arm = bench.read_json(path)
        if arm['mode'] != 'offline_'+engine:
            raise ValueError('Mislabeled arm')
        arms[engine] = arm
    if len({(a['input_sha256'], a['corpus_sha256'], a['reference_sha256']) for a in arms.values()}) != 1:
        raise ValueError('Unequal replay inputs')
    truth = bench.read_json(labels)
    refs = {r['id']: r['reference'] for r in truth['items']}
    if not refs or len(refs) != len(truth['items']):
        raise ValueError('Missing or duplicate reference IDs')
    result = {}
    for engine, arm in arms.items():
        if [p['id'] for p in arm['predictions']] != list(refs):
            raise ValueError('Changed cohort')
        stats = bench.evaluate(out/(engine+'.json'), out/(engine+'.freeze.json'), labels)
        joint = returned = named = negatives = 0
        for pred in arm['predictions']:
            ref = refs[pred['id']]
            rows = pred['rows']
            negatives += bool(rows and not ref['contact_first_name'])
            def identity(row):
                return all(bench.compare(k, row.get(k), ref[k]) for k in
                           ('company_domain','contact_first_name','contact_last_name','contact_job_title'))
            named += any(identity(r) for r in rows)
            returned += any(any(r[k] for k in CHANNELS) for r in rows)
            joint += any(identity(r) and any(bench.compare(k,r[k],ref[k]) for k in CHANNELS)
                         for r in rows)
        result[engine] = dict(commit=arm['commit'], companies=len(refs),
            missing_pages=sum(not p['pages'] for p in arm['predictions']),
            name_role_top3=named, any_person_channel_returned_top3=returned,
            name_role_channel_exact_top3=joint, predictions_on_unnamed_references=negatives,
            fields={k:stats['fields'][k] for k in CHANNELS})
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    run = sub.add_parser('replay')
    run.add_argument('engine', choices=ENGINES)
    for name in ('inputs','pages','out'):
        run.add_argument(name, type=Path)
    run.add_argument('--commit', required=True)
    evaluate = sub.add_parser('score')
    evaluate.add_argument('out', type=Path)
    evaluate.add_argument('labels', type=Path)
    args = parser.parse_args()
    sys.addaudithook(offline)
    if args.command == 'replay':
        if not re.fullmatch('[a-f0-9]{40}',args.commit):
            parser.error('Expected full revision')
        replay(args.engine,args.inputs,args.pages,args.out,args.commit)
    else:
        print(json.dumps(score(args.out,args.labels),indent=2))
