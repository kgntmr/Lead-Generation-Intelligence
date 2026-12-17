"""Requested-title relevance, scored independently of identity confidence.

Curated concepts stay authoritative. Structural facets (department,
specialisation, level and scope) extend matching to titles outside the seed
and veto false matches such as Stock or Credit Controller for a requested
Financial Controller. Spelling variants are corrected only towards known
title vocabulary. An imported ESCO label is admitted as an equivalent only
when its facets agree. Semantic similarity alone never establishes role
equivalence, so no embedding score is used here.
"""
from difflib import SequenceMatcher
import re

from .titles import CONCEPTS, normalized

try:  # Optional research extra; difflib gives the same bounded behaviour.
    from rapidfuzz import fuzz as _fuzz
    def _ratio(a, b):
        return _fuzz.ratio(a, b)
except ImportError:  # pragma: no cover - exercised only without the extra
    def _ratio(a, b):
        return SequenceMatcher(None, a, b).ratio()*100

MODES = ('exact', 'equivalent', 'related')
TIERS = {'exact': 3, 'equivalent': 2, 'related': 1}
FALLBACKS = ('executive_fallback', 'operations_fallback')
VETO = {'former', 'retired', 'ex', 'assistant', 'deputy', 'acting', 'interim', 'aspiring',
        'trainee', 'intern', 'junior', 'student', 'vacancy', 'vacant', 'previously',
        'elect', 'designate', 'apprentice', 'graduate'}
SCOPE = {'group', 'divisional', 'division', 'regional', 'region', 'country', 'global',
         'european', 'europe', 'international', 'national', 'corporate', 'senior', 'ireland',
         'irish', 'uk', 'emea', 'site', 'emeia'}
DEPARTMENTS = {
    'finance': {'finance', 'financial', 'fiscal'},
    'accounting': {'accounting', 'accountancy', 'accounts'},
    'operations': {'operations', 'operational', 'ops'},
    'production': {'production', 'manufacturing', 'plant', 'factory'},
    'it': {'it', 'ict', 'technology', 'information', 'tech', 'digital'},
    'systems': {'systems', 'erp'},
    'supply': {'supply', 'chain'},
    'logistics': {'logistics', 'distribution', 'transport', 'fleet'},
    'procurement': {'procurement', 'purchasing', 'buying'},
    'warehouse': {'warehouse', 'warehousing'},
    'inventory': {'stock', 'inventory', 'materials'},
    'credit': {'credit', 'collections'},
    'payroll': {'payroll'},
    'tax': {'tax', 'taxation'},
    'treasury': {'treasury'},
    'audit': {'audit'},
    'sales': {'sales'},
    'commercial': {'commercial'},
    'marketing': {'marketing'},
    'hr': {'hr', 'people', 'human', 'resources', 'personnel'},
    'quality': {'quality', 'qa'},
    'engineering': {'engineering'},
    'maintenance': {'maintenance'},
    'projects': {'project', 'projects'},
    'customer': {'customer', 'service', 'services'},
    'legal': {'legal', 'compliance'},
    'safety': {'safety', 'health', 'ehs', 'environmental'},
}
DEPARTMENT = {word: dept for dept, words in DEPARTMENTS.items() for word in words}
# Adjacent functions that may be related, never equivalent.
AFFINITY = {frozenset(p) for p in [('finance', 'accounting'), ('it', 'systems'),
                                   ('operations', 'production'), ('supply', 'logistics'),
                                   ('supply', 'procurement'), ('sales', 'commercial')]}
LEVEL = {'chief': 6.0, 'president': 6.0, 'vp': 5.5, 'director': 5.0, 'head': 4.0,
         'controller': 3.5, 'comptroller': 3.5, 'manager': 3.0, 'lead': 2.5, 'leader': 2.5,
         'supervisor': 2.5, 'accountant': 2.0, 'officer': 2.0, 'specialist': 2.0,
         'coordinator': 2.0, 'executive': 2.0, 'analyst': 1.5, 'administrator': 1.5,
         'clerk': 1.0}
HEAD_SYNONYM = {'comptroller': 'controller', 'leader': 'lead'}
CONCEPT_LEVEL = {'finance.cfo': 6.0, 'exec.ceo': 6.0, 'ops.coo': 6.0, 'it.cio': 6.0}
FILLER = {'of', 'and', 'the', 'for', 'to', 'a', 'an', 'in'}
EXECUTIVE_WORDS = [{'managing', 'director'}, {'chief', 'executive'}, {'general', 'manager'},
                   {'owner'}, {'founder'}, {'proprietor'}, {'president'}]


def facets(title):
    """Department, specialisation, head noun, level, scope and modifiers of one title."""
    words = normalized(title.replace('&', ' and ').replace('/', ' ')).split()
    out = dict(departments=set(), specialisation=set(), scope=set(), veto=set(), head=None, level=None)
    if not words:
        return out
    if words[:2] == ['vice', 'president']:
        words = ['vp']+words[2:]
    head_index = None
    if words[0] == 'head' and len(words) > 2 and words[1] == 'of':
        head_index = 0
    elif words[0] == 'chief' and words[-1] == 'officer':
        head_index = 0
    else:
        for i in range(len(words)-1, -1, -1):
            if words[i] in LEVEL and words[i] not in {'chief', 'executive'}:
                head_index = i
                break
        else:
            if 'executive' in words:
                head_index = len(words)-1-words[::-1].index('executive')
    for i, w in enumerate(words):
        if i == head_index:
            continue
        if w in VETO:
            out['veto'].add(w)
        elif w in SCOPE:
            out['scope'].add(w)
        elif w in DEPARTMENT:
            out['departments'].add(DEPARTMENT[w])
        elif w in FILLER or (w == 'officer' and words[0] == 'chief'):
            continue
        else:
            out['specialisation'].add(w)
    if head_index is not None:
        head = words[head_index]
        out['head'] = HEAD_SYNONYM.get(head, head)
        out['level'] = LEVEL.get(head)
    return out


class Matcher:
    """Classify discovered titles against one or more requested titles."""

    def __init__(self, requested, *, mode='related', custom=(), aliases=None, taxonomy=None):
        if mode not in MODES:
            raise ValueError('Unknown match mode')
        requested = [' '.join(t.split()) for t in requested if isinstance(t, str) and t.strip()]
        if not 1 <= len(requested) <= 10 or any(len(t) > 120 for t in requested):
            raise ValueError('Expected one to ten requested titles')
        self.requested = requested
        self.mode = mode
        self.custom = {normalized(t) for t in custom}
        known = {}
        for key, spec in CONCEPTS.items():
            for label in [spec['label'], *spec['aliases']]:
                # Two-letter abbreviations stay ambiguous, as in the curated seed.
                if len(label) > 2:
                    known[normalized(label)] = key
        for label, key in (aliases or {}).items():
            if key in CONCEPTS:
                known.setdefault(normalized(label), key)
        self.known = known
        self.esco = {}
        for item in (taxonomy or {}).get('items', ()):
            if item.get('source') == 'ESCO':
                self.esco.setdefault(normalized(item['label']), set()).add(item['concept'])
        vocab = set(DEPARTMENT) | set(LEVEL) | SCOPE | {'officer', 'of'}
        for label in [*known, *self.esco, *map(normalized, requested), *self.custom]:
            vocab.update(label.split())
        self.words = vocab | FILLER | VETO | {'vice'}
        self.vocab = {w for w in vocab if len(w) >= 5}

    # Resolution helpers -------------------------------------------------
    def _core(self, title):
        words = normalized(title.replace('&', ' and ')).split()
        return ' '.join(w for w in words if w not in SCOPE)

    def _concept(self, title):
        text = normalized(title.replace('&', ' and '))
        if text in self.known:
            return self.known[text], False
        core = self._core(title)
        if core in self.known:
            return self.known[core], True
        return None, False

    def correct(self, title):
        """Correct misspelled words only towards known title vocabulary."""
        words = normalized(title).split()
        fixed = []
        changed = False
        for w in words:
            if len(w) < 5 or w in self.vocab or w in DEPARTMENT or w in VETO:
                fixed.append(w)
                continue
            scored = sorted(((_ratio(w, v), v) for v in self.vocab if v[0] == w[0]), reverse=True)
            if scored and scored[0][0] >= 85 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
                fixed.append(scored[0][1])
                changed = True
            else:
                fixed.append(w)
        return ' '.join(fixed), changed

    def is_title(self, text, *, strict=False):
        """True when text reads as an occupational title (known label or head noun).

        Strict mode, for free text without delimiters, also requires every word
        to be title vocabulary, so a preceding name or verb is never absorbed.
        """
        if not text or len(text) > 120:
            return False
        if self._concept(text)[0] or normalized(text) in self.custom or normalized(text) in self.esco:
            return True
        if strict and not set(normalized(text.replace('&', ' and ')).split()) <= self.words:
            return False
        f = facets(text)
        return bool(f['head'] and (f['departments'] or f['specialisation'] or f['head'] in {'director', 'controller', 'accountant'}))

    def level(self, title, concept=None):
        if concept in CONCEPT_LEVEL:
            return CONCEPT_LEVEL[concept]
        if concept:
            return facets(CONCEPTS[concept]['label'])['level'] or 3.0
        return facets(title)['level'] or 3.0

    # Classification -----------------------------------------------------
    def classify(self, discovered):
        """Return the best requested-title match, or a rejection with a reason."""
        best = None
        for index, requested in enumerate(self.requested):
            result = self._one(requested, discovered)
            if self.mode == 'exact' and result['match'] == 'equivalent':
                result.update(match=None, score=0, reasons=['equivalent_not_requested'])
            result.update(requested=requested, requested_index=index)
            key = (TIERS.get(result['match'], 0) or (0.5 if result['match'] in FALLBACKS else 0),
                   result['score'], -index)
            if best is None or key > best[0]:
                best = (key, result)
        out = best[1]
        out['discovered'] = discovered
        return out

    def _one(self, requested, discovered):
        reasons = []
        none = lambda reason, **kw: dict(match=None, score=0, reasons=reasons+[reason], **kw)
        if not discovered or not normalized(discovered):
            return none('empty_title')
        d_facets = facets(discovered)
        if d_facets['veto']:
            return none('modifier_veto', modifiers=sorted(d_facets['veto']))
        r_text, d_text = normalized(requested), normalized(discovered)
        if r_text == d_text:
            return dict(match='exact', score=100, concept=self._concept(requested)[0], reasons=['identical_title'],
                        scope=sorted(d_facets['scope']))
        if re.search(r'\b(?:non executive|nonexecutive|ned)\b', d_text):
            return none('non_executive')
        if d_text in self.custom:
            return dict(match='exact', score=99, concept=None, reasons=['custom_title'], scope=[])
        r_concept, _ = self._concept(requested)
        d_concept, scoped = self._concept(discovered)
        corrected = False
        if not d_concept:
            fixed, corrected = self.correct(discovered)
            if corrected:
                d_concept, scoped = self._concept(fixed)
                if fixed == r_text:
                    return dict(match='equivalent', score=93, concept=r_concept,
                                reasons=['spelling_variant'], scope=[])
                if d_concept:
                    reasons.append('spelling_variant')
                    d_facets = facets(fixed)
                    discovered = fixed
        penalty = 3 if corrected else 0
        scope = sorted(d_facets['scope'])
        if self._core(discovered) == self._core(requested):
            return dict(match='equivalent', score=95-penalty, concept=r_concept or d_concept,
                        reasons=reasons+['scope_variant'], scope=scope)
        r_facets = facets(requested)
        if r_concept and d_concept:
            return self._concepts(requested, discovered, r_concept, d_concept, r_facets, d_facets,
                                  reasons, penalty, scope)
        # One or both titles lie outside the curated seed.
        r_esco = self.esco.get(r_text, set()) | {
            c for label, key in self.known.items() if key == r_concept for c in self.esco.get(label, ())}
        d_esco = self.esco.get(normalized(discovered), set())
        if r_esco & d_esco and self._compatible(r_facets, d_facets, strict=True):
            return dict(match='equivalent', score=85-penalty, concept=r_concept,
                        reasons=reasons+['esco_shared_occupation'], scope=scope)
        if d_concept and not r_concept:
            fallback = self._fallback(d_concept, r_facets)
            if fallback:
                return dict(match=fallback, score=40, concept=d_concept, reasons=reasons+['fallback_function'], scope=scope)
        if not d_concept:
            fallback = self._fallback_facets(d_facets, r_facets, r_concept)
            if fallback:
                return dict(match=fallback, score=35, concept=None, reasons=reasons+['fallback_function'], scope=scope)
        return self._structural(r_facets, d_facets, reasons, penalty, scope, r_concept, d_concept)

    def _fallback(self, d_concept, r_facets, r_concept=None):
        d_function = d_concept.split('.')[0]
        r_function = r_concept.split('.')[0] if r_concept else None
        if d_function == 'exec' and r_function != 'exec':
            return 'executive_fallback'
        if d_function == 'ops' and r_function != 'ops' and not (r_facets['departments'] & {'operations', 'production'}):
            return 'operations_fallback'
        return None

    def _fallback_facets(self, d_facets, r_facets, r_concept):
        r_function = r_concept.split('.')[0] if r_concept else None
        words = d_facets['specialisation'] | ({d_facets['head']} if d_facets['head'] else set())
        if r_function != 'exec' and any(group <= words for group in EXECUTIVE_WORDS) and not d_facets['departments']:
            return 'executive_fallback'
        if (r_function != 'ops' and d_facets['departments'] & {'operations', 'production'}
                and not r_facets['departments'] & {'operations', 'production'}
                and not d_facets['specialisation']):
            return 'operations_fallback'
        return None

    def _compatible(self, r, d, *, strict):
        if r['departments'] != d['departments']:
            return False
        if strict and (r['specialisation'] != d['specialisation'] or r['head'] != d['head']):
            return False
        return True

    def _related_score(self, r_level, d_level):
        distance = abs((d_level or 3.0)-(r_level or 3.0))
        return max(50.0, 75-6*distance+(2 if (d_level or 0) > (r_level or 0) else 0))

    def _concepts(self, requested, discovered, r_concept, d_concept, r_facets, d_facets, reasons, penalty, scope):
        if r_concept == d_concept:
            return dict(match='equivalent', score=90-penalty, concept=d_concept,
                        reasons=reasons+['curated_alias'], scope=scope)
        if r_concept.split('.')[0] == d_concept.split('.')[0]:
            if self.mode != 'related':
                return dict(match=None, score=0, concept=d_concept, reasons=reasons+['related_not_requested'], scope=scope)
            why = 'curated_related' if d_concept in CONCEPTS[r_concept]['related'] else 'same_function'
            score = self._related_score(self.level(requested, r_concept), self.level(discovered, d_concept))
            return dict(match='related', score=score-penalty, concept=d_concept, reasons=reasons+[why], scope=scope)
        fallback = self._fallback(d_concept, r_facets, r_concept)
        if fallback:
            return dict(match=fallback, score=40 if fallback == 'executive_fallback' else 35,
                        concept=d_concept, reasons=reasons+['fallback_function'], scope=scope)
        return dict(match=None, score=0, concept=d_concept, reasons=reasons+['department_mismatch'], scope=scope)

    def _structural(self, r, d, reasons, penalty, scope, r_concept, d_concept):
        none = lambda reason: dict(match=None, score=0, concept=d_concept, reasons=reasons+[reason], scope=scope)
        if not d['head']:
            return none('no_role_noun')
        if not d['departments'] and not d['specialisation']:
            return none('department_unstated')
        if (r['level'] or 0) >= 3 and d['head'] in {'clerk','administrator','coordinator','analyst'}:
            return none('support_role')
        if r['departments'] and d['departments'] and not (r['departments'] & d['departments']):
            if len(d['departments']) != 1:
                return none('specialisation_conflict')
            if not any(frozenset((a, b)) in AFFINITY for a in r['departments'] for b in d['departments']):
                return none('department_mismatch')
            if self.mode != 'related':
                return none('related_not_requested')
            return dict(match='related', score=self._related_score(r['level'], d['level'])-5-penalty,
                        concept=d_concept, reasons=reasons+['adjacent_department'], scope=scope)
        if r['departments'] != d['departments']:
            # A specialisation in place of the requested department, such as
            # Stock or Credit Controller for Financial Controller.
            return none('specialisation_conflict' if r['departments'] and not d['departments'] else 'department_mismatch')
        if d['specialisation'] - r['specialisation'] and not r['specialisation'] <= d['specialisation']:
            return none('specialisation_conflict')
        same_head = r['head'] == d['head']
        if same_head and r['specialisation'] == d['specialisation']:
            if self.mode == 'exact':
                return none('equivalent_not_requested')
            return dict(match='equivalent', score=88-penalty, concept=r_concept or d_concept,
                        reasons=reasons+['structural_equivalent'], scope=scope)
        if self.mode != 'related':
            return none('related_not_requested')
        why = ('additional_specialisation' if d['specialisation'] > r['specialisation']
               else 'broader_title' if d['specialisation'] < r['specialisation'] else 'different_level')
        narrower = 3 if why != 'different_level' else 0
        return dict(match='related', score=self._related_score(r['level'], d['level'])-narrower-penalty,
                    concept=d_concept, reasons=reasons+[why], scope=scope)


def default_titles(function):
    """Requested titles when none are supplied: the function's curated priority labels."""
    from .profile_recovery import PRIORITY
    prefix = {'finance': 'finance.', 'operations': 'ops.', 'it': 'it.', 'executive': 'exec.'}[function]
    keys = [k for k in PRIORITY if k.startswith(prefix)]
    keys += [k for k in CONCEPTS if k.startswith(prefix) and k not in keys]
    return [CONCEPTS[k]['label'] for k in keys][:5]
