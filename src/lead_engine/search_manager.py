"""Finite, company-only search. One reservation per attempted provider lookup."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
import time

from .find_contacts import project, validate
from .domain_mx import lookup
from .research_plan import search_plan, PLAN_VERSION
from .research_index import fingerprint, SCHEMA
from .titles import CONCEPTS, linkedin_reference

VERSION = 'managed-1'
# Conservative local ceilings, not promises of upstream capacity.
# Daily attempts, monthly attempts, minimum interval between starts in seconds.
LIMITS = {
    'yacy': (500, 10000, 0), 'searxng': (60, 1000, 3),
    'mwmbl': (40, 1000, 1.1), 'you': (100, 3000, 1),
    'parallel': (50, 1000, 1), 'gdelt': (30, 600, 6),
    'commoncrawl': (20, 400, 6), 'wayback': (20, 400, 6),
}
LOCATORS = {'gdelt', 'commoncrawl', 'wayback', 'yacy'}
FUNCTION = dict(finance='finance.', operations='ops.', it='it.', executive='exec.')


@dataclass
class Batch:
    rows: list
    failure: str | None = None
    retry_after: int = 0


class Budget:
    """SQLite single-writer transactions also fence concurrent CLI invocations."""
    def __init__(self, index):
        self.index = index
        with index.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS search_usage (
                provider TEXT, day TEXT, used INTEGER, PRIMARY KEY(provider,day))''')
            db.execute('''CREATE TABLE IF NOT EXISTS search_pause (
                provider TEXT PRIMARY KEY, until REAL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS search_recent (
                digest TEXT PRIMARY KEY, until REAL)''')

    def pace(self, provider):
        # Wait only for our normal inter-request spacing, never retry a failure.
        with self.index.db() as db:
            row = db.execute('SELECT until FROM search_pause WHERE provider=?',(provider,)).fetchone()
        delay = row[0]-self.index.clock() if row else 0
        if 0 < delay <= LIMITS[provider][2]:
            time.sleep(delay)

    def reserve(self, provider, digest):
        daily, monthly, spacing = LIMITS[provider]
        with self.index.db() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.index.clock()
            day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
            db.execute('DELETE FROM search_usage WHERE day < ?', (day[:7],))
            db.execute('DELETE FROM search_recent WHERE until<=?', (now,))
            if db.execute('SELECT 1 FROM search_recent WHERE digest=?', (digest,)).fetchone():
                return 'duplicate'
            month, today = db.execute('''SELECT coalesce(sum(used),0),
                coalesce(sum(CASE WHEN day=? THEN used ELSE 0 END),0)
                FROM search_usage WHERE provider=? AND substr(day,1,7)=?''',
                (day, provider, day[:7])).fetchone()
            if month >= monthly or today >= daily:
                return 'monthly_limit' if month >= monthly else 'daily_limit'
            if db.execute('SELECT 1 FROM search_pause WHERE provider=? AND until>?',
                          (provider,now)).fetchone():
                return 'cooldown'
            db.execute('''INSERT INTO search_usage VALUES (?,?,1)
                ON CONFLICT(provider,day) DO UPDATE SET used=used+1''', (provider,day))
            db.execute('INSERT OR REPLACE INTO search_pause VALUES (?,?)', (provider,now+spacing))
            db.execute('INSERT INTO search_recent VALUES (?,?)', (digest,now+120))
        return None

    def finish(self, provider, digest, batch):
        with self.index.db() as db:
            now = self.index.clock()
            if batch.failure:
                wait = max(batch.retry_after, 3600 if batch.failure=='http_429' else 60)
                db.execute('UPDATE search_pause SET until=max(until,?) WHERE provider=?',
                           (now+wait,provider))
            # Retain hashes only. Successful full reports have their own longer TTL.
            db.execute('UPDATE search_recent SET until=? WHERE digest=?', (now+60,digest))


def _enough(report, function):
    if report.get('identity_v2'):
        # Stop early only for a confirmed requested-title match with a channel.
        return any(row['title_match'] in ('exact', 'equivalent') and row['identity_confidence'] == 'high'
                   and row['contact_linkedin_profile_url']
                   and (row['contact_email_address'] or row['contact_phone_number'])
                   for row in report['rows'])
    return any(row['role_concept'].startswith(FUNCTION[function])
               and row['contact_linkedin_profile_url']
               and (row['contact_email_address'] or row['contact_phone_number'])
               for row in report['rows'])


def _key(row):
    # Identical snippets from multiple engines are one observation. Keep
    # contradictory evidence at the same profile URL for the conflict checks.
    url = linkedin_reference(row['url']) or row['url'].split('#')[0].rstrip('/')
    return fingerprint([url, row['title'].strip(), ' '.join(row['excerpt'].split())])


def _channels(report, local):
    """Only supplied first-party documents can substantiate a direct channel."""
    local_rows = local['rows']+[r for rows in local.get('sections', {}).values() for r in rows]
    groups = [('rows', report['rows'])]+[(k, v) for k, v in report.get('sections', {}).items()]
    for row in [r for _, rows in groups for r in rows]:
        matches = [r for r in local_rows if all(r[k]==row[k] for k in (
            'contact_first_name','contact_last_name','role_concept')) and
            (not r['contact_linkedin_profile_url'] or not row['contact_linkedin_profile_url']
             or r['contact_linkedin_profile_url']==row['contact_linkedin_profile_url'])]
        for field, refs in [('contact_email_address','email_sources'),('contact_phone_number','phone_sources')]:
            if not row[field]:
                continue
            if len(matches)==1 and matches[0][field]==row[field]:
                row[refs] = matches[0][refs]
            else:
                row[field], row[refs] = '', []
                if field=='contact_email_address':
                    row['email_origin'] = 'none'
        if row['selection_basis']=='direct' and not (row['contact_email_address'] or row['contact_phone_number']):
            row['selection_basis']='profile_reference'
    local_sites = {u for r in local_rows for u in r['identity_sources']}
    def keep(rows):
        return [r for r in rows if (r['selection_basis']=='employer_mention'
                and local_sites.intersection(r['identity_sources'])) or any(r[k] for k in
            ('contact_linkedin_profile_url','contact_email_address','contact_phone_number'))]
    report['rows'] = keep(report['rows'])
    for key, rows in groups[1:]:
        report['sections'][key] = keep(rows)
    report['stages'].update(returned=len(report['rows']),
        published=sum(bool(r['contact_email_address']) for r in report['rows']),
        direct_lines=sum(bool(r['contact_phone_number']) for r in report['rows']))
    return report


def managed(company, domain, pages, *, providers, index, fetch, method='baseline',
            function='finance', enhanced=False, reviewed=(), research=False, routing=None,
            budget=8, compare=False, resolver=None, frozen=None,
            knowledge=None, identity=None, recorded=None):
    """Compare on identical planned batches or escalate progressively until enough."""
    domain = validate(company,domain,pages)
    if (not re.fullmatch(r"[\w &.,'’()-]{2,160}",company)
            or not any(c.isalpha() for c in company)
            or not providers or set(providers)-LIMITS.keys()
            or type(budget) is not int or not 1<=budget<=13):
        raise ValueError('Expected company name, supported sources and 1–13 searches')
    replay = frozen is not None
    if replay and (knowledge is not None or set(providers)!={'parallel'} or resolver is not None or index is not None
                   or fetch is not None or compare or not isinstance(frozen,dict)):
        raise ValueError('Replay accepts frozen Parallel batches only')
    providers = [p for p in LIMITS if p in providers]
    plan = search_plan(company,domain,method,function,reviewed=reviewed)
    observations = ()
    adaptive = identity is not None and not replay and not compare
    if identity is not None and not replay:
        from .title_search import title_plan, choose
        plan = title_plan(plan, company, domain, identity, reviewed)
    hint = None
    if knowledge is not None:
        if (company, domain) != (knowledge.company, knowledge.domain):
            raise ValueError('Research graph scope mismatch')
        if adaptive:
            observations = knowledge.observations()
            departed = {r['value']['name'] for r in observations if r['predicate']=='departure_report'}
            hint = next((r['value']['concept'] for r in observations if
                         r['predicate']=='employer_mention' and r['value']['name'] not in departed
                         and identity.matcher.classify(r['value']['title'])['match'] in ('exact','equivalent')), None)
        elif not compare:
            hint = knowledge.hint(function)
            if hint:
                # The only graph-derived text is a fixed taxonomy label. Keep
                # every job, its budget, and any reviewed alias query.
                first = 5 if any(j['batch']==5 for j in plan) else 0
                plan.sort(key=lambda j: j['batch'] != first)
                label = CONCEPTS[hint]['label']
                prefix = 'site:linkedin.com ' if first==5 else ''
                plan[0]['search_queries'][0] = f'{prefix}{company} {label}'
    routing = routing or dict(status='UNKNOWN',mailbox='NOT_CHECKED')
    key = fingerprint([VERSION,SCHEMA,PLAN_VERSION,company,domain,pages,providers,plan,method,
                       function,enhanced,reviewed,research,routing['status'],resolver is not None,budget,compare])
    if knowledge is not None:
        key = fingerprint([key,'research-graph-1',hint])
    if identity is not None:
        from .employer_identity import reviewed_key
        key = fingerprint([key,*identity.key(),observations,reviewed_key(reviewed)])
    cached = None if replay else index.get(key)
    if cached is not None:
        cached['index_hit'] = True
        cached['search']['dispatched'] = 0
        return cached
    if compare and budget < len(providers):
        raise ValueError('Comparison budget must cover every selected provider')
    if resolver is not None:
        routing = lookup(resolver,domain)
    quota = None if replay else Budget(index)
    def score(rows):
        return project(company,domain,pages,rows,routing,research=research,function=function,
                       enhanced=enhanced,reviewed=reviewed,identity=identity,observations=observations)

    local = report = score([])
    batches = {p:[] for p in providers}
    seen, disabled, attempted = set(), set(), set()
    combined, history, locators = [], [], []
    calls = 0
    stop = 'exhausted'
    # Give each web engine the same first question, then search profile
    # references before generic site queries in a head-to-head trial.
    web = set(providers)-LOCATORS
    if compare:
        plan.sort(key=lambda j: {0:0,5:1,1:2,2:3}.get(j['batch'],4))
    remaining = list(plan)
    while remaining:
        job, gap = (choose(remaining, report, prior_card=bool(hint)) if adaptive
                    else (remaining.pop(0), None))
        if compare and calls and budget-calls < len(web-disabled):
            stop = 'budget'
            break
        for provider in providers:
            if not compare and _enough(report,function):
                stop = 'supported_contact'
                break
            if calls>=budget:
                stop = 'budget'
                break
            if provider in disabled or (provider in LOCATORS and provider in attempted):
                continue
            queries = job['search_queries']
            if provider!='parallel' or compare:
                choice = -1 if reviewed and job['batch']==(5 if any(j['batch']==5 for j in plan) else 0) else 0
                queries = [queries[choice]]
            if provider in LOCATORS:
                queries = [company] if provider=='yacy' else []
            digest = fingerprint([provider,company,domain,queries])
            event = dict(source=provider,batch=None if provider in LOCATORS else job['batch'],
                         queries=queries,attempted=False)
            if gap and provider not in LOCATORS:
                event['reason'] = gap
            history.append(event)
            attempted.add(provider)
            # A batch recorded before an interruption is reused, never resent or recharged.
            stored = (None if replay or recorded is None else
                      recorded(provider,company,domain,dict(job,search_queries=queries)))
            live = not replay and stored is None
            if live:
                quota.pace(provider)
            reason = quota.reserve(provider,digest) if live else None
            if reason:
                event['state'] = reason
                disabled.add(provider)
                continue
            calls += 1
            event['attempted'] = not replay
            start = time.monotonic()
            if replay:
                batch = (Batch(frozen[job['batch']]) if job['batch'] in frozen
                         else Batch([], 'missing_batch'))
            elif stored is not None:
                batch = stored
                event['recovered'] = True
            else:
                batch = fetch(provider,company,domain,dict(job,search_queries=queries))
                quota.finish(provider,digest,batch)
            event.update(elapsed_ms=round((time.monotonic()-start)*1000),
                         state=batch.failure or ('ok' if batch.rows else 'empty'),
                         count=len(batch.rows),sha256=fingerprint(batch.rows))
            if batch.failure:
                disabled.add(provider)
                continue
            if provider in LOCATORS:
                for record in batch.rows:
                    locators.append(dict(url=record['url'],observed=record.get('observed'),
                                         source=provider,review='pending'))
                continue
            added = 0
            batches[provider].extend(batch.rows)
            for row in batch.rows:
                signature = _key(row)
                if signature not in seen:
                    seen.add(signature)
                    combined.append(row)
                    added += 1
            before = len(report['rows'])
            if added:
                report = _channels(score(combined),local)
            event.update(unique=added,contact_delta=len(report['rows'])-before)
        if stop!='exhausted' or disabled.issuperset(set(providers)-LOCATORS):
            break

    if not compare and _enough(report,function):
        stop = 'supported_contact'
    if compare:
        # Standalone scores reuse the same in-memory responses, without extra calls.
        comparisons = {}
        for provider, rows in batches.items():
            if provider in LOCATORS:
                continue
            completed = [h for h in history if h['source']==provider and h['state'] in ('ok','empty')]
            if completed:
                result = _channels(score(rows),local)
                comparisons[provider] = dict(batches=[h['batch'] for h in completed],
                                               rows=result['rows'])
        # A partial trial must not award a win to the provider that stayed up.
        report['comparison'] = comparisons
        report['paired_complete'] = (len(comparisons)==len(web) and bool(web)
            and not disabled.intersection(web)
            and len({tuple(v['batches']) for v in comparisons.values()})==1)
    report.update(method=method,function=function,index_hit=False,locators=locators,
        search=dict(provider='managed',dispatched=0 if replay else calls,replay=replay,paid_requests=0,
                    completed=sum(h['state'] in ('ok','empty') for h in history),
                    failure='partial' if disabled else None,stop=stop),
        methodology=dict(version=VERSION,plan_version=PLAN_VERSION,parser=SCHEMA,plan=plan,
                         providers=providers,runs=history,budget=budget,compare=compare,
                         local_contacts=len(local['rows']),enhanced=enhanced,reviewed_aliases=list(reviewed)))
    if knowledge is not None:
        selected = {r['contact_linkedin_profile_url'].casefold()
                    for group in [report['rows'], *report.get('sections', {}).values()] for r in group}
        selected.update(r['url'] for r in report.get('diagnostics', {}).get('profiles', [])
                        if r['decision']=='rejected')
        references = {u.casefold() for row in combined if (u:=linkedin_reference(row['url']))}
        report['unresolved_profiles'] = sorted(references-selected)
        report['methodology']['knowledge_role'] = hint
    if not disabled and not replay:
        index.put(key,report)
    return report
