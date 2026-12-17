"""Step 4: company identity resolution for identity v2.

Recognise the employer's legal name, trading names, reviewed aliases,
Irish geographic and legal-form variants, a leading "The" or trailing
"Company", and initialisms. Parents and subsidiaries are distinguished:
a reviewed relationship identifies a related company, never the employer
itself, and an unreviewed group or regional variant is only a corporate
family resemblance. Neither transfers employment to the requested company
on its own; both stop a related-company headline from being read as a
contradiction. Reviewed alternative websites are employer publishers for
names and roles only; mail on them needs its own reviewed mail-domain claim.
"""
import re

from .research_evidence import employer_key
from .mail_routing import valid_domain

LEGAL = r'(?:(?:private |public )?(?:limited company|unlimited company)|ltd|limited|plc|dac|clg|uc|teoranta|teo|llc|llp|lp|inc|incorporated|corp|corporation|co|gmbh|bv|sa|ag)'
IRISH = r'(?:ireland|irl|ie|eire|éire|\(ireland\)|\(irl\))'
# Group-level qualifiers only. A foreign or regional entity (UK, USA, NI, Europe)
# is a separate employer and stays a contradiction unless reviewed.
FAMILY = {'group', 'holdings', 'holding', 'international', 'global', 'worldwide'}
FILLER = {'the', 'and', 'of', 'company', 'co'}
GENERIC = {'irish', 'dublin', 'cork', 'national', 'international', 'global', 'general', 'united',
           'first', 'european', 'atlantic', 'group', 'services', 'solutions', 'industries'}
# Match classes that read as the requested employer, strongest first.
TARGET = ('exact', 'truncated', 'abbreviation')
RELATED = ('parent', 'subsidiary')


def _words(value):
    text = re.sub(r'[()]', ' ', value.casefold())
    return employer_key(text).split()


def core(value):
    """Name without legal form, Irish qualifier, leading 'The' or trailing 'Company'."""
    words = _words(value)
    while words and re.fullmatch(LEGAL, words[-1]):
        words.pop()
    while words and re.fullmatch(IRISH, words[-1]):
        words.pop()
        while words and re.fullmatch(LEGAL, words[-1]):
            words.pop()
    if words and words[0] == 'the':
        words = words[1:]
    if len(words) > 1 and words[-1] in {'company', 'co'}:
        words.pop()
    return words


def stem(words):
    """Distinctive name without corporate-family qualifiers."""
    out = list(words)
    while len(out) > 1 and out[-1] in FAMILY:
        out.pop()
    return out


def initialism(words):
    letters = [w[0] for w in words if w not in FILLER and not re.fullmatch(LEGAL, w)]
    return ''.join(letters) if len(letters) >= 3 else ''


class Reviewed(tuple):
    """Reviewed aliases, carrying reviewed relationships and alternative websites.

    Behaves as the plain alias tuple that the rest of KLI already threads.
    """

    def __new__(cls, aliases=(), relations=(), domains=()):
        self = super().__new__(cls, tuple(aliases))
        self.relations = tuple((kind, name) for kind, name in relations
                               if kind in {'subsidiary_of', 'parent_of'} and isinstance(name, str))
        self.domains = tuple(sorted({d for d in domains if valid_domain(d) == d}))
        return self

    def key(self):
        return [list(self), [list(r) for r in self.relations], list(self.domains)]


def reviewed_key(reviewed):
    return reviewed.key() if isinstance(reviewed, Reviewed) else list(reviewed or ())


class EmployerIdentity:
    def __init__(self, company, reviewed=()):
        names = [company, *reviewed]
        for legal in re.split(r'\s+(?:t/a|trading as|dba)\s+', company, flags=re.I):
            if len(legal.strip()) >= 4:
                names.append(legal)
        if ' - ' in company:
            names.extend(p for p in company.split(' - ') if len(p.split()) >= 2 and len(p.strip()) >= 6)
        self.names = {' '.join(c) for n in names if (c := core(n))}
        self.compact = {n.replace(' ', '') for n in self.names}
        self.initials = {i for n in self.names if (i := initialism(n.split()))}
        self.stems = {' '.join(stem(n.split())) for n in self.names}
        self.relations = {}
        for kind, name in getattr(reviewed, 'relations', ()):
            c = ' '.join(core(name))
            if c and c not in self.names:
                # subsidiary_of names the parent; parent_of names a subsidiary.
                self.relations[c] = 'parent' if kind == 'subsidiary_of' else 'subsidiary'
        self.domains = set(getattr(reviewed, 'domains', ()))

    def match(self, text):
        """Return exact, truncated, abbreviation, parent, subsidiary, family, other or none."""
        text = (text or '').strip(' ,;:')
        if not text:
            return 'none'
        truncated = text.endswith(('...', '…'))
        clean = text.rstrip('.…').strip() if truncated else text
        words = core(clean)
        if not words:
            return 'none'
        label = ' '.join(words)
        if truncated:
            compact = label.replace(' ', '')
            if len(compact) >= 5 and any(n.startswith(compact) for n in self.compact):
                return 'truncated'
            return 'other'
        if label in self.names or label.replace(' ', '') in self.compact:
            return 'exact'
        if label in self.relations:
            return self.relations[label]
        if len(words) == 1 and words[0] in self.initials and clean.replace('.', '').isupper():
            return 'abbreviation'
        family = ' '.join(stem(words))
        if family in self.stems and not set(family.split()) <= GENERIC:
            return 'family'
        return 'other'

    def publisher(self, host):
        return host in self.domains


def from_store(store, company_id, company, domain):
    """Reviewed aliases, relationships and alternative websites for one exact employer."""
    from .company_identity import reviewed_observations
    from .discovery_scope import reviewed_websites
    from .research_review import current_aliases
    aliases = current_aliases(store, company_id, company, domain)
    with store.engine.connect() as c:
        relations = [(r['kind'], r['name']) for v, _ in reviewed_observations(c, company_id)
                     if v['identity_basis'] == 'registration_and_name' for r in v['relationships']]
        domains = reviewed_websites(c, company_id) - {domain}
    return Reviewed(aliases, relations[:20], domains)
