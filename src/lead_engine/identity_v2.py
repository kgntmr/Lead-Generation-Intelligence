"""Opt-in identity matching v2: flexible profile extraction with diagnostics.

Each public search result is read in several formats (LinkedIn Position
lines, professional headlines, role-at-employer statements, dated
experience lists, directory records and the Experience field). Names,
employers, titles, dates and profile references are extracted
independently, then reconciled per profile reference. Title relevance
(title_match) and identity confidence are scored separately. Every
discovered profile reference receives a recorded decision: accepted,
review, withheld or rejected, with a reason, so losses can be measured at
each stage.

No fetching, no guessed profiles and no automatic acceptance: rows remain
pending review exactly as in the original method.
"""
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
import re

from .profile_recovery import BAD_CONTEXT, ROLES, clean_name, company_key
from .research_evidence import person_key
from .employer_identity import RELATED, TARGET, EmployerIdentity
from .title_match import FALLBACKS, TIERS, Matcher, default_titles
from .titles import linkedin_reference, normalized

VERSION = 'identity-v2.4'
CONFIDENCE = ('high', 'medium', 'low')
LABEL = {'high': 'confirmed', 'medium': 'probable', 'low': 'review'}
CAPS = {'main': 3, 'executive_fallback': 3, 'operations_fallback': 3, 'review': 5}
SEP = re.compile(r'\s+[-–—|·]\s+')
HISTORICAL = re.compile(r'\b(?:resigned|left the company|ended|until|stepped down|former(?:ly)?|retired|previously|was)\b', re.I)
CLOSED_RANGE = re.compile(r'\b(?:19|20)\d{2}\s*[-–—]\s*(?:\w{3,9}\s+)?(?:19|20)\d{2}\b')
PRESENT = re.compile(r'\b(?:19|20)\d{2}\s*[-–—]\s*(?:present|current|now)\b', re.I)
ISO = re.compile(r'\b\d{4}-\d{2}-\d{2}\b')
ROLE_STOP = re.compile(r'\s{2,}|\s+[·|]\s+|\s+[-–—]\s+|,|\(|\s(?=(?:19|20)\d{2}\b)|\s+(?:at|@)\s+', re.I)


class Options:
    """Requested titles and matching preferences for one run."""

    def __init__(self, titles=(), *, function='finance', mode='related', taxonomy=None, taxonomy_sha=None):
        titles = list(titles) or default_titles(function)
        self.matcher = Matcher(titles, mode=mode, aliases=ROLES, taxonomy=taxonomy)
        self.titles, self.mode = self.matcher.requested, mode
        self.taxonomy = (taxonomy or {}).get('version')
        self.taxonomy_sha = taxonomy_sha

    def key(self):
        return [VERSION, self.titles, self.mode, self.taxonomy, self.taxonomy_sha]

    def describe(self):
        return dict(version=VERSION, requested_titles=self.titles, match_mode=self.mode,
                    taxonomy_version=self.taxonomy)


def aliases_for(company, reviewed=()):
    """Employer identity for this company: names, variants and reviewed relationships."""
    return EmployerIdentity(company, reviewed)


def employer_match(text, identity):
    return identity.match(text)


def _role_phrase(text, matcher):
    """Longest leading phrase that reads as a title; trailing scope words are dropped."""
    phrase = ROLE_STOP.split(text, maxsplit=1)[0].strip(' .;:')
    # A job description sometimes follows a title without punctuation.
    phrase = re.split(r'\s+(?=(?:I am|responsible for|presently|duties include|main jobs|responsibilities include|•|present\b))',phrase,maxsplit=1,flags=re.I)[0]
    words = phrase.split()[:8]
    # Prefer a complete curated role over a sentence headed by that role.
    if len(words)>=5 and not matcher.is_title(phrase,strict=True):
        for k in range(len(words)-1,0,-1):
            candidate=' '.join(words[:k])
            if matcher._concept(candidate)[0] and normalized(words[k]) not in {'and','of','for','at'}:
                return candidate,text[len(candidate):]
    for k in range(len(words), 0, -1):
        candidate = ' '.join(words[:k])
        if k > 1 and normalized(words[k-1]) in {'ireland', 'irish', 'uk', 'dublin', 'cork', 'galway', 'limerick'}:
            continue
        if matcher.is_title(candidate):
            return candidate, ' '.join(words[k:])+text[len(phrase):]
    return None, text


def _status(suffix):
    head = suffix[:100]
    if PRESENT.search(head):
        return 'current'
    if HISTORICAL.search(head) or CLOSED_RANGE.search(head):
        return 'historical'
    dates = ISO.findall(head)
    if len(dates) > 1:
        return 'historical'
    if dates and dates[0] > date.today().isoformat():
        return 'future'
    return 'stated'


def _modifier(suffix):
    m = re.match(r'^(?:assistant|intern|elect|designate|trainee)\b', suffix.strip(), re.I)
    if m or BAD_CONTEXT.search(suffix[:40]):
        return (m[0] if m else BAD_CONTEXT.search(suffix[:40])[0]).lower()
    return None


def claims(row, company, matcher, *, reviewed=()):
    """Independently extracted employment claims from one search result."""
    aliases = aliases_for(company, reviewed)
    title = row.get('title') or ''
    excerpt = row.get('excerpt') or ''
    found = []
    prefix_recognised = False

    def add(fmt, employer, role, status='stated', start='', evidence='', modifier=None, match=None):
        found.append(dict(format=fmt, employer=(employer or '')[:120], role=role or '',
                          employer_match=match or (employer_match(employer, aliases) if employer else 'none'),
                          status=status, start=start, modifier=modifier, evidence=evidence[:240]))

    # 1. LinkedIn Position line: full employer prefix, then the role phrase.
    first = excerpt.split('\n', 1)[0].strip()
    if first.startswith('Position: '):
        position = first.removeprefix('Position: ').strip()
        matched = False
        boundaries = [b for b in re.finditer(r'\s+', position[:160])
                      if employer_match(position[:b.start()], aliases) == 'exact']
        # Longest employer prefix first, so a legal suffix never joins the role.
        for boundary in boundaries[-1:]:
            prefix_recognised = True
            rest = re.sub(r'^[-–—|:]\s+', '', position[boundary.end():])
            role, suffix = _role_phrase(rest, matcher)
            if not role:
                continue
            # Do not silently absorb a subsidiary into the role on a partial prefix.
            if not matcher.is_title(role, strict=True) and matcher.classify(role)['match']!='equivalent':
                continue
            suffix = suffix.strip()
            if re.match(r'^(?:at |@|of |to )', suffix, re.I):
                # The prefix matched coincidentally; the role is at another employer.
                add('position', position[:boundary.start()], role, 'other_employer', evidence=first, match='other')
                matched = True
                break
            dates = ISO.findall(suffix[:100])
            add('position', position[:boundary.start()], role, _status(suffix),
                start=dates[0] if len(dates) == 1 else '', evidence=first, modifier=_modifier(suffix), match='exact')
            matched = True
            break
        if prefix_recognised and not matched:
            add('position', company, '', 'stated', evidence=first, match='exact')
            found[-1]['role_text'] = ' '.join(ROLE_STOP.split(rest, maxsplit=1)[0].split()[:8])

    # 2. Headline in the result title: "Name - Role at Employer | LinkedIn" and variants.
    clean_title = re.sub(r'\s*[|\-–—]\s*LinkedIn\s*$', '', title, flags=re.I)
    parts = SEP.split(clean_title)
    if len(parts) >= 2:
        rest = parts[1:]
        pair = re.split(r'\s+(?:at|@)\s+', rest[0], maxsplit=1, flags=re.I)
        if len(pair) == 2 and matcher.is_title(pair[0]):
            add('headline', pair[1], pair[0], 'historical' if HISTORICAL.match(pair[0]) else 'stated',
                evidence=clean_title)
        elif len(rest) >= 2 and matcher.is_title(rest[0]):
            add('headline', rest[1], rest[0], evidence=clean_title)
        elif len(rest) >= 2 and matcher.is_title(rest[1]):
            add('directory_record', rest[0], rest[1], evidence=clean_title)
        elif matcher.is_title(rest[0]):
            add('headline', '', rest[0], evidence=clean_title)
        elif employer_match(rest[0], aliases) in TARGET:
            add('headline', rest[0], '', evidence=clean_title)

    # 3. Experience field: the profile's listed employer, without a role.
    for m in re.finditer(r'\bExperience:\s*([^·|\n]{2,90})', excerpt):
        add('experience_field', m[1].strip(), '', evidence=m[0])

    # 4. Role-at-employer statements and dated experience lists in the excerpt.
    body = excerpt[:1200]
    for line in body.split('\n'):
        line = line.strip(' *#')
        if not line or line.startswith(('Position: ', 'Experience:')):
            continue
        for sentence in re.split(r'(?<=[.!?])\s+', line):
            for m in re.finditer(r'\s+(?:at|@)\s+(?P<emp>[^·|,;.\n()]{2,90}(?:\.{3})?)', sentence):
                words = re.split(r'[·|]', sentence[:m.start()])[-1].split()[-8:]
                role = pre = None
                for k in range(len(words), 0, -1):
                    candidate = ' '.join(words[-k:])
                    if candidate[:1].isupper() and matcher.is_title(candidate, strict=True):
                        role, pre = candidate, (words[-k-1].lower() if k < len(words) else '')
                        break
                if not role:
                    continue
                lead = role.split()[0].lower()
                if lead in {'former', 'formerly', 'previously', 'ex'}:
                    pre, role = lead, role.split(' ', 1)[1] if ' ' in role else ''
                if not role:
                    continue
                employer = re.split(r'\s+(?:in|based in|from|since)\s+', m['emp'], maxsplit=1)[0]
                if normalized(employer) in {'in','on','at','the','a','an','our','my'}:
                    continue
                status = ('historical' if pre in {'previously', 'formerly', 'former', 'was', 'ex', 'ex-'}
                          else 'current' if pre in {'currently', 'now'} else _status(sentence[m.end():]))
                add('role_statement', employer, role, status, evidence=sentence[max(0, m.start()-60):m.end()+40])
        items = [p.strip() for p in re.split(r'\s+·\s+', line)]
        for i in range(len(items)-1):
            if matcher.is_title(items[i]) and not re.search(r'\s(?:at|@)\s', items[i]):
                tail = ' '.join(items[i+2:i+3])
                if not (PRESENT.search(tail) or CLOSED_RANGE.search(tail)):
                    continue
                add('dated_experience', items[i+1], items[i], 'current' if PRESENT.search(tail) else 'historical',
                    evidence=' · '.join(items[i:i+3]))
    unique, seen = [], set()
    for c in found:
        key = (c['format'], c['employer_match'], normalized(c['role']), c['status'])
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique, prefix_recognised


HONORIFIC = re.compile(r'^(?:dr|mr|mrs|ms|miss|prof|professor|sir)\.?\s+', re.I)
EXTRA_CREDENTIALS = re.compile(r'(?:[,\s]+(?:CTA|AITI|ATT|CA|CIMA|FCCA|ACCA|ACA|FCA|CPA|MBA|MSc|BSc|BA|BComm|PhD|CFA|ACMA|CGMA|FCMA|AMCT|ACT|CIPS|MCIPS|FCIPS|CEng|MIEI|FIEI|PMP|LLB|BL|DipIFR))+\s*$')


def _name(row, matcher):
    title = HONORIFIC.sub('', (row.get('title') or '').strip())
    head = re.split(r'(\s+[-–—|·]\s+)', title, maxsplit=1)
    head[0] = EXTRA_CREDENTIALS.sub('', head[0])
    name = clean_name(''.join(head))
    if name and matcher.is_title(name):
        return None
    return name


def reconcile(url, rows, company, matcher, *, reviewed=()):
    """One decision per profile reference, with its evidence and explanation."""
    names, all_claims, prefix = set(), [], False
    for row in rows:
        name = _name(row, matcher)
        if name:
            names.add(name)
        found, recognised = claims(row, company, matcher, reviewed=reviewed)
        all_claims.extend(found)
        prefix = prefix or recognised
    # Duplicated snippets must not push contradictory evidence off the audit trail.
    distinct = {}
    for c in all_claims:
        signature = tuple(c.get(k) for k in ('format','employer','role','status','start','modifier'))
        distinct.setdefault(signature, c)
    all_claims = list(distinct.values())
    record = dict(url=url, employer_prefix_recognised=prefix, results=len(rows),
                  formats=sorted({c['format'] for c in all_claims}), claims=all_claims[:12])
    def decide(decision, reason, **extra):
        record.update(decision=decision, reason=reason, **extra)
        return record
    if not names:
        return decide('rejected', 'invalid_name')
    from .reconcile_v2 import compatible
    if any(not compatible(a,b) for a in names for b in names):
        return decide('rejected', 'name_conflict')
    name = min(names,key=lambda n:(-len(n.split()),-len(n),n))
    record['name'] = name
    target = [c for c in all_claims if c['employer_match'] in TARGET]
    others = [c for c in all_claims if c['employer_match'] == 'other' and c['role']]
    # Parents, subsidiaries and group variants are related companies, never
    # contradictions and never the employer without separate evidence.
    corporate = [c for c in all_claims if c['employer_match'] in (*RELATED, 'family') and c['role']]
    if not target:
        related = [dict(c, pairing='reviewed_'+c['employer_match']+'_company') for c in corporate
                   if c['employer_match'] in RELATED and c['status'] in {'stated', 'current'}]
        if related:
            target = related
        elif corporate:
            return decide('withheld', 'related_company_unreviewed')
        else:
            return decide('rejected' if others else 'withheld', 'other_employer' if others else 'employer_not_found')
    context = [m[0].lower() for r in rows if (m := BAD_CONTEXT.search(r.get('title') or ''))]
    if context:
        historical = {'retired', 'former', 'previously'} & set(context)
        return decide('rejected', 'historical_employment' if historical else 'modifier_veto')
    current = [c for c in target if c['status'] in {'stated', 'current'}]
    if any(c['status'] == 'future' for c in target) and not current:
        return decide('rejected', 'future_start')
    if not current:
        return decide('rejected', 'historical_employment')
    # A current role elsewhere in the headline, position or statement contradicts the target.
    contradiction = [c for c in others if c['status'] in {'stated', 'current'}
                     and c['format'] in {'headline', 'position', 'role_statement', 'dated_experience'}]
    # A joint headline alone cannot confer employment at either company. A
    # separate full position for the same role can disambiguate a joint listing.
    aliases = aliases_for(company, reviewed)
    def joint_listing(claim):
        parts = re.split(r'\s+&\s+', claim['employer'])
        return (len(parts) == 2 and any(employer_match(x, aliases)=='exact' for x in parts)
                and any(c['format']=='position' and c['employer_match']=='exact'
                        and normalized(c['role'])==normalized(claim['role']) for c in current))
    joint = [c for c in contradiction if joint_listing(c)]
    if len(contradiction) != len(joint):
        return decide('rejected', 'contradictory_employer')
    modified = [c for c in current if c['modifier']]
    roles = [c for c in current if c['role'] and not c['modifier']]
    if modified and not roles:
        return decide('rejected', 'modifier_veto')
    employer_only = [c for c in current if not c['role'] and not c.get('pairing')]
    unattached = [c for c in all_claims if c['employer_match'] == 'none' and c['role'] and c['status'] in {'stated', 'current'}]
    if not roles:
        if employer_only and unattached:
            roles = [dict(c, pairing='experience_field_employer') for c in unattached]
        else:
            return decide('withheld', 'role_unparsed', role_text=next(
                (c['role_text'] for c in all_claims if c.get('role_text')), ''))
    matches = [(matcher.classify(c['role']), c) for c in roles]
    matched = [(m, c) for m, c in matches if m['match']]
    if not matched:
        first = matches[0][0]
        return decide('withheld', 'title_not_requested', title=roles[0]['role'],
                      title_reasons=first['reasons'])
    def strength(pair):
        m, c = pair
        tier = TIERS.get(m['match'], 0.5 if m['match'] in FALLBACKS else 0)
        return (tier, m['score'], c['format'] == 'position')
    best_match, best = max(matched, key=strength)
    concepts = {m.get('concept') or 'custom:'+normalized(c['role']) for m, c in matches}
    changed = False
    if len(concepts) > 1:
        # Promotions and role changes: one dated current role supersedes undated
        # titles. Never choose a stale requested title over the latest role.
        dated = [(m, c) for m, c in matches if c['start'] or c['status'] == 'current']
        undated = [(m, c) for m, c in matches if not (c['start'] or c['status'] == 'current')]
        recency = lambda pair: (pair[1]['status'] == 'current', pair[1]['start'])
        if dated and undated:
            top = max(dated, key=recency)
            if sum(recency(p) == recency(top) for p in dated) == 1:
                if not top[0]['match']:
                    return decide('withheld', 'title_not_requested', title=top[1]['role'],
                                  title_reasons=top[0]['reasons']+['latest_role'])
                best_match, best = top
                concepts = {best_match.get('concept') or 'custom:'+normalized(best['role'])}
                changed = True
    explicit = [c for c in roles if c['employer_match'] == 'exact' and not c.get('pairing')]
    formats = {c['format'] for c in explicit}
    explanation = []
    if explicit:
        explanation.append('explicit_current_employer:'+'+'.join(sorted(formats)))
    if any(c['employer_match'] == 'truncated' for c in roles):
        explanation.append('truncated_employer')
    if joint:
        explanation.append('joint_headline_with_separate_position')
    if best.get('pairing'):
        explanation.append(best['pairing'])
    if len(concepts) > 1:
        explanation.append('title_disagreement')
    if changed:
        explanation.append('latest_dated_role')
    if any(c['employer_match'] == 'abbreviation' for c in roles):
        explanation.append('abbreviated_employer')
    explanation.extend(sorted({'related_company_claim:'+c['employer_match'] for c in corporate
                               if c['employer_match'] not in {x['employer_match'] for x in target}}))
    if any(c['status'] == 'current' for c in roles):
        explanation.append('marked_current')
    start = next((c['start'] for c in roles if c['start']), '')
    if not explicit or len(concepts) > 1:
        confidence = 'low'
    elif len(formats) >= 2 or (formats & {'position'} and any(c['format'] == 'headline' and c['employer_match'] == 'exact' for c in roles)):
        confidence = 'high'
        explanation.append('independent_fields_agree')
    else:
        confidence = 'medium'
    if changed and confidence == 'high':
        confidence = 'medium'
    return decide('accepted', 'matched', name=name, title=best['role'], title_match=best_match,
                  start=start, evidence=best['evidence'], format=best['format'],
                  identity=dict(confidence=confidence, explanation=explanation))


def profiles(results, company, options, stats, *, reviewed=()):
    """People for ranking plus one diagnostic record per profile reference."""
    by_url, order = defaultdict(list), {}
    for rank, row in enumerate(results):
        url = linkedin_reference(row['url'])
        if not url:
            continue
        url=url.casefold()
        by_url[url].append(row)
        order.setdefault(url, rank)
    records = [reconcile(url, rows, company, options.matcher, reviewed=reviewed) for url, rows in by_url.items()]
    accepted = [r for r in records if r['decision'] == 'accepted']
    by_name = defaultdict(list)
    for r in accepted:
        by_name[person_key(r['name'])].append(r)
    people = []
    for group in by_name.values():
        suffixes = {r['url'].rsplit('-', 1)[-1] for r in group}
        same = len(group) == 1 or (len(suffixes) == 1 and re.fullmatch('[a-f0-9]{8,12}', next(iter(suffixes)))
                                   and len({r['title_match'].get('concept') or normalized(r['title']) for r in group}) == 1)
        chosen = [min(group, key=lambda r: (len(r['url']), order[r['url']]))] if same else group
        for r in group:
            if r not in chosen:
                r.update(decision='rejected', reason='duplicate_profile')
        for r in chosen:
            identity = dict(r['identity'])
            if not same:
                # Namesakes stay separate; neither inherits the other's channels.
                identity = dict(confidence='low', explanation=identity['explanation']+['ambiguous_identity'])
                r['identity'] = identity
            concept = r['title_match'].get('concept') or 'custom:'+normalized(r['title'])
            people.append(dict(name=r['name'], title=r['title'], concept=concept, url=r['url'],
                               start=r['start'], evidence=r['evidence'], rank=order[r['url']],
                               headline=r['format'] in {'headline', 'directory_record'} or 'headline' in r['formats'],
                               title_match=r['title_match'], identity=identity, ambiguous=not same,
                               employer_evidence=[dict(format=c['format'], employer=c['employer'],
                                                       match=c['employer_match'], evidence=c['evidence'])
                                                  for c in r['claims'] if c['employer_match'] in (*TARGET, *RELATED)][:4]))
    funnel = Counter(profile_urls=len(records))
    for r in records:
        named = r['reason'] not in {'invalid_name', 'name_conflict'}
        funnel['name_parsed'] += named
        employer = named and r['reason'] not in {'employer_not_found', 'other_employer'}
        funnel['employer_recognised'] += employer
        current = employer and r['reason'] not in {'historical_employment', 'future_start', 'contradictory_employer'}
        funnel['current_employment'] += current
        parsed = current and r['reason'] not in {'role_unparsed', 'modifier_veto'}
        funnel['role_parsed'] += parsed
        funnel['title_matched'] += parsed and r['reason'] != 'title_not_requested'
        funnel['identity_resolved'] += r['decision'] == 'accepted' and not r.get('identity', {}).get('confidence') == 'low'
        stats['v2_'+r['decision']] += 1
    stats['profile_urls'] = len(records)
    return people, records, dict(funnel)


def classify_staff(entries, options):
    """First-party records: keep requested-title and fallback matches only."""
    kept = []
    for entry in entries:
        m = options.matcher.classify(entry['title'])
        if not m['match']:
            continue
        role = m.get('concept') or 'custom:'+normalized(entry['title'])
        kept.append(dict(entry, concept=role, title_match=m, ambiguous=False,
                         identity=dict(confidence='medium', explanation=['employer_site_listing']),
                         employer_evidence=[dict(format='employer_site', employer='', match='exact',
                                                 evidence=entry.get('evidence', ''))]))
    return kept


def finalize(person):
    """Recalculate identity confidence after combination and corroboration."""
    identity = dict(person.get('identity') or dict(confidence='medium', explanation=['employer_site_listing']))
    explanation = list(identity['explanation'])
    level = identity['confidence']
    if person.get('site_source') and person.get('url') and 'employer_site_listing' not in explanation:
        explanation.append('employer_site_agrees')
    support = person.get('publisher_count', 0) >= 2
    if support and not person.get('ambiguous') and level != 'high' and 'title_disagreement' not in explanation:
        level = 'high' if level == 'medium' else 'medium'
        explanation.append('independent_publishers')
    person['identity'] = dict(confidence=level, explanation=explanation)
    match = person['title_match']['match']
    if level == 'low':
        person['section'] = 'review'
    elif match in FALLBACKS:
        person['section'] = match
    else:
        person['section'] = 'main'
    return person


def order(people):
    rank = {c: i for i, c in enumerate(CONFIDENCE)}
    def key(p):
        m = p['title_match']
        return (list(CAPS).index(p['section']), -TIERS.get(m['match'], 0), -m['score'],
                m.get('requested_index', 0), rank[p['identity']['confidence']],
                -p.get('evidence_score', 0), p['rank'], p['url'])
    return sorted(people, key=key)


def row_fields(person, options):
    m = person['title_match']
    return dict(requested_title=m.get('requested', ''), discovered_title=person['title'],
                title_match=m['match'], title_match_score=m['score'],
                title_match_reasons=m.get('reasons', []),
                identity_confidence=person['identity']['confidence'],
                identity_label=LABEL[person['identity']['confidence']],
                identity_explanation=person['identity']['explanation'],
                employer_evidence=person.get('employer_evidence', []))


def for_graph(report):
    """Keep pending main and fallback identities separate. Never import review-only rows."""
    def eligible(key, rows):
        return [r for r in rows if r.get('section') == key
                and r.get('identity_confidence') in ('high', 'medium')][:CAPS[key]]
    return dict(report, rows=eligible('main', report['rows']),
                sections={k:eligible(k, report['sections'][k]) for k in FALLBACKS})


def outcomes(diagnostics, candidates, people, sections, dropped):
    """Record where every accepted profile ended up, or the later stage that dropped it."""
    placed = {r['contact_linkedin_profile_url']: key for key, rows in sections.items()
              for r in rows if r['contact_linkedin_profile_url']}
    survivors = {p['url'] for p in people if p.get('url')}
    for record in diagnostics['profiles']:
        if record['decision'] != 'accepted':
            continue
        url = record['url']
        if url in placed:
            record['returned'] = placed[url]
            if placed[url] == 'review':
                record['decision'] = 'review'
        else:
            record['decision'] = 'withheld'
            record['reason'] = dropped.get(url) or ('identity_or_employment_conflict' if url not in survivors
                                                    else 'not_returned')
    funnel = dict(diagnostics['funnel'])
    for key, rows in sections.items():
        funnel['returned_'+key] = len(rows)
    reasons = Counter((r['decision'], r['reason']) for r in diagnostics['profiles'])
    return dict(funnel=funnel, profiles=diagnostics['profiles'],
                reasons=[dict(decision=d, reason=r, count=n) for (d, r), n in sorted(reasons.items())])


def add_arguments(parser):
    group = parser.add_argument_group('identity v2 (opt-in)')
    group.add_argument('--identity-v2', action='store_true',
                       help='Use flexible extraction, requested-title matching and identity confidence')
    group.add_argument('--title', action='append',
                       help='Requested job title; repeat in priority order (default: the function\'s curated titles)')
    group.add_argument('--title-match', choices=('exact', 'equivalent', 'related'), default='related',
                       help='Widest title relationship admitted to the main results')
    group.add_argument('--title-taxonomy', type=Path,
                       help='Pinned taxonomy JSON built by lead_engine.taxonomy (ESCO labels)')


def from_arguments(parser, enabled, titles, mode, taxonomy_path, function):
    if not enabled:
        if titles or taxonomy_path or mode != 'related':
            parser.error('Title options require --identity-v2')
        return None
    taxonomy = digest = None
    if taxonomy_path:
        from .contact_benchmark import read_json, sha
        taxonomy, digest = read_json(taxonomy_path), sha(taxonomy_path)
    try:
        return Options(titles or (), function=function, mode=mode, taxonomy=taxonomy, taxonomy_sha=digest)
    except ValueError as error:
        parser.error(str(error))
