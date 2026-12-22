"""W08/W11: deterministic validation of model-proposed company claims.

The model proposes (semantic step). This module decides (deterministic step):
source and passage existence, exact quote containment, company identity,
numbers and units read from the quote itself, qualifiers and bounds, currency,
period, current/historical/forecast classification, scope, duplicates,
corroboration and conflicts. An accepted claim is ``source_supported`` and
``review: pending``; nothing here promotes a claim into the graph.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

FIELDS = ('employees', 'revenue', 'erp_system', 'reporting_technology', 'business_activity',
          'historical_change', 'company_relationship')
PRIORITY = ('employees', 'revenue', 'erp_system')
PRODUCTS = ('erp_system', 'reporting_technology')
TENDER_HOSTS = {'etenders.gov.ie', 'ted.europa.eu', 'data.gov.ie'}
SUFFIXES = {'ltd', 'limited', 'dac', 'plc', 'uc', 'clg', 'unlimited', 'company', 'co', 'teoranta', 'teo', 'cuideachta',
            'gníomhaíochta', 'ainmnithe', 'inc', 'llc', 'gmbh', 'bv', 'sa', 'the'}
NUM = r'\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?'
NUMBER = re.compile(NUM)
YEAR = re.compile(r'(?<![\d,.])(19[5-9]\d|20[0-4]\d)(?:\s*/\s*(\d{2,4}))?(?!\d|,\d)')
ANCHOR_YEAR = re.compile(r'\b(?:since|founded(?: in)?|established(?: in)?|set up in|incorporated(?: in)?|dating (?:back )?to)\s*$', re.I)
FY = re.compile(r'\bFY\s?(\d{2}|20\d\d)\b', re.I)
PROPER = re.compile(r"\b[A-Z][A-Za-z0-9'-]+")
TEXT_STOP = {'the', 'this', 'these', 'its', 'it', 'in', 'on', 'at', 'and', 'of', 'for', 'with', 'from', 'by', 'a', 'an',
             'group', 'company', 'since', 'after', 'before', 'during'}
EMPLOYEE_AFTER = re.compile(r'^\s*(?:\+|plus\b)?\s*(?:-?\s*strong\b|(?:[a-z-]+\s+){0,3}?(?:employees?|staff|people|workers|jobs|personnel|colleagues|team members|ftes?|full[- ]time|workforce))', re.I)
EMPLOYEE_BEFORE = re.compile(r'(?:employ(?:s|ed|ing|er of|ment of)?|workforce|headcount|staff(?:ing)? (?:of|numbers?|count|levels?)|team of|people employed|number of employees|employees?:?)\b[^.\d]{0,30}$', re.I)
MORE_THAN = re.compile(r'(?:more than|over|in excess of|upwards of|above|exceeding|greater than|>)\s*$', re.I)
AT_LEAST = re.compile(r'(?:at least|minimum of|no fewer than|no less than|a minimum of)\s*$', re.I)
UP_TO = re.compile(r'(?:up to|maximum of|as many as)\s*$', re.I)
BELOW = re.compile(r'(?:under|fewer than|less than|below|just under)\s*$', re.I)
APPROX = re.compile(r'(?:about|approximately|approx\.?|around|circa|c\.|nearly|almost|roughly|some|close to|~|estimated|an estimated)\s*$', re.I)
BETWEEN = re.compile(r'between\s*$', re.I)
RANGE_AFTER = re.compile(r'^\s*(?:-|–|—|to|and)\s*(' + NUM + r')', re.I)
JOB_CREATION = re.compile(r'\b(?:creat\w*|new|additional|extra|announc\w*|add(?:ing|ed|s)?|recruit\w*|hire|hiring)\b', re.I)
FORECAST = re.compile(r'\b(?:will|plans? to|planned|expects? to|expected to|aims? to|target(?:s|ed|ing)?|is set to|are set to|forecast|projected|anticipat\w*|hopes? to|intends? to|over the next|by the end of|scheduled to|due to (?:be|open|create)|expects?|expecting|forecasts|forecasting|predicts?|predicting|aims? for|aiming (?:for|to)|on track (?:for|to)|(?<!than )(?<!as )expected (?:\w+ ){0,4}(?:of|to)|(?:could|should|may|might|would) (?:\w+ )?(?:reach|exceed|hit|top|surpass|rise to|grow to))\b', re.I)
PRESENT = re.compile(r'\b(?:now|currently|today|at present|presently)\b', re.I)
CURRENCY = {'€': 'EUR', 'eur': 'EUR', 'euro': 'EUR', 'euros': 'EUR', '£': 'GBP', 'gbp': 'GBP', 'stg': 'GBP',
            'sterling': 'GBP', '$': 'USD', 'usd': 'USD', 'us$': 'USD', 'dollars': 'USD'}
MULT = {'k': 1e3, 'thousand': 1e3, 'm': 1e6, 'mn': 1e6, 'mln': 1e6, 'million': 1e6, 'bn': 1e9, 'billion': 1e9}
MONEY = re.compile(r'(?P<c1>us\$|€|£|\$|\beur\b|\bgbp\b|\busd\b|\bstg\b)?\s?(?P<n>' + NUM + r')\s?(?P<m>bn|billion|mln|mn|million|thousand|m|k)?\b\s*(?P<c2>euros?\b|eur\b|gbp\b|sterling\b|stg\b|usd\b|dollars\b)?', re.I)
REVENUE_WORDS = re.compile(r'turnover|revenues?|sales|income|top[- ]line', re.I)
NOT_REVENUE = re.compile(r'invest|funding|grant|contract (?:worth|valued)|capital|loan|raised|acquisition|facility|expansion|project|profit|ebitda|loss', re.I)
GROUP = re.compile(r'\bgroup\b|worldwide|globally|\bglobal\b|internationally|across (?:\d+|several|multiple) countries|group-wide', re.I)
SITE = re.compile(r'\b(?:site|plant|factory|facility|warehouse|campus|depot)\b', re.I)
DIVISION = re.compile(r'\bdivision\b', re.I)
ERP_CATALOGUE = [
    ('Microsoft Dynamics 365 Business Central', r'business\s*central|d365\s*bc\b|dynamics\s*365\s*bc\b'),
    ('Microsoft Dynamics NAV', r'dynamics\s*nav\b|navision|\bnav\s*20\d\d'),
    ('Microsoft Dynamics AX', r'dynamics\s*ax\b|axapta'),
    ('Microsoft Dynamics 365 Finance and Operations', r'dynamics\s*365\s*(?:finance|f\s*&\s*o|for finance|supply chain)|d365\s*(?:f\s*&\s*o|fo|finance)\b'),
    ('Microsoft Dynamics GP', r'dynamics\s*gp\b|great plains'),
    ('Microsoft Dynamics 365', r'dynamics\s*365|microsoft dynamics'),
    ('SAP S/4HANA', r's/?4\s*hana'),
    ('SAP Business One', r'sap\s*business\s*one|sap\s*b1\b'),
    ('SAP Business ByDesign', r'bydesign'),
    ('SAP ECC', r'sap\s*ecc\b|sap\s*r/3'),
    ('SAP', r'\bsap\b'),
    ('Oracle NetSuite', r'netsuite'),
    ('Oracle JD Edwards', r'jd\s*edwards|\bjde\b'),
    ('Oracle E-Business Suite', r'e-business suite|oracle\s*ebs\b'),
    ('Oracle Fusion Cloud ERP', r'oracle\s*(?:fusion|cloud\s*erp)'),
    ('Oracle', r'\boracle\b'),
    ('Sage X3', r'sage\s*x3|sage\s*enterprise\s*management'),
    ('Sage 200', r'sage\s*200'), ('Sage 300', r'sage\s*300'), ('Sage 50', r'sage\s*50\b'),
    ('Sage Intacct', r'sage\s*intacct'), ('Sage', r'\bsage\b'),
    ('Epicor', r'epicor'), ('Infor', r'\binfor\b|syteline'), ('SYSPRO', r'syspro'), ('Odoo', r'\bodoo\b'),
    ('Acumatica', r'acumatica'), ('IFS', r'\bifs\s*(?:cloud|applications|erp)\b'), ('QAD', r'\bqad\b'),
    ('Exact', r'\bexact\s*(?:globe|online|synergy)\b'), ('Unit4', r'\bunit\s?4\b'), ('Workday', r'\bworkday\b'),
    ('Kerridge', r'kerridge'), ('abas ERP', r'\babas\b'), ('Priority ERP', r'priority\s*erp'),
]
REPORTING_CATALOGUE = [
    ('Microsoft Power BI', r'power\s*bi'), ('Tableau', r'tableau'), ('Qlik', r'\bqlik'),
    ('Microsoft Excel', r'microsoft excel|\bexcel\b(?=\s*(?:spreadsheets?|reports?|reporting|workbooks?|files?|models?|based|sheets?|-based))'),
    ('Spreadsheets', r'\bspreadsheets?\b'),  # the product is not named, so it is not called Excel
    ('SQL Server Reporting Services', r'\bssrs\b|sql server reporting services'), ('Looker', r'\blooker\b'),
    ('Jet Reports', r'jet\s*(?:reports|analytics)'), ('Zebra BI', r'zebra\s*bi'), ('IBM Cognos', r'cognos'),
    ('Microsoft Fabric', r'microsoft\s*fabric'), ('Snowflake', r'snowflake'), ('Databricks', r'databricks'),
    ('Sisense', r'sisense'), ('Domo', r'\bdomo\b'), ('Board', r'board international'),
]
_ERP = [(n, re.compile(p, re.I)) for n, p in ERP_CATALOGUE]
_REPORTING = [(n, re.compile(p, re.I)) for n, p in REPORTING_CATALOGUE]
REPLACED_BEFORE = re.compile(r'(?:\b(?:migrat\w*|mov\w*|switch\w*|upgrad\w*|transition\w*|went|chang\w*)\s+(?:\w+\s+){0,2}from|replac\w*|retir\w*|sunset\w*|decommission\w*|moving off|away from)\b[^.;]{0,40}$', re.I)
# Suggests an earlier system without saying the company moved off it.
UNCLEAR_BEFORE = re.compile(r'\b(?:legacy|previous(?:ly)?|former(?:ly)?|old|outdated)\b[^.;]{0,40}$', re.I)
STATUS_CUES = {
    'implementing': re.compile(r'\bimplementing\b|is (?:being )?(?:rolled out|implemented|deployed)|rolling out|migration (?:is )?(?:underway|in progress)|currently migrating|in the process of|project (?:is )?underway', re.I),
    'live': re.compile(r'went live|go[- ]live|gone live|is (?:now )?live|now live|live on|runs? on|running|\buses\b|\busing\b|use of|utilis\w+|utiliz\w+|operat(?:es|ing) (?:on|with)|implemented|deployed|rolled out|powered by|relies on|(?:upgraded|migrated|moved|switched|transitioned) (?:\w+ ){0,4}to|standardised on|standardized on|in place|our (?:erp|system|reporting)', re.I),
    'selected': re.compile(r'\bselected\b|\bchose\b|\bchosen\b|\bsigned\b|will (?:implement|move|migrate|deploy|go live)|plans? to (?:implement|move|migrate|deploy)|decided to|has opted|awarded', re.I),
}
RELATIONSHIP_CUES = {
    'parent_company': r'part of|subsidiary of|owned by|member of the|a division of|a company of|wholly[- ]owned|parent compan|belongs to|acquired by',
    'acquired_by': r'acquired by|bought by|purchased by|taken over by|sold to|acquisition (?:of [^.]{0,60} )?by',
    'subsidiary': r'subsidiar|\bowns\b|group compan|sister compan|division|its companies',
    'acquired': r'acquired|acquisition of|\bbought\b|purchased|takeover of|merged with|merger',
    'group_member': r'\bgroup\b|sister compan|member of',
    'supplier': r'supplier|supplies|supplied|provider|sourced from|supplied by|manufactur\w+ for',
    'customer': r'customer|client|supplies? to|works? with|serves|supplier to',
    'distributor': r'distribut|reseller|stockist|agent for|dealer|sole agent',
    'erp_partner': r'partner|implemented by|implementation|consultan|reseller|worked with|delivered by|selected',
    'association_member': r'\bmember|membership|accredited|certified|affiliate',
}
_REL = {k: re.compile(v, re.I) for k, v in RELATIONSHIP_CUES.items()}


def norm(text: str) -> str:
    text = (text or '').casefold()
    text = text.translate(str.maketrans({'’': "'", '‘': "'", '“': '"', '”': '"', '–': '-', '—': '-', '\u00a0': ' ',
                                          '‐': '-', '‑': '-', '′': "'"}))
    return re.sub(r'\s+', ' ', text).strip()


def _words(text: str) -> str:
    text = norm(text).replace('&', ' and ')
    return ' ' + re.sub(r'[^a-z0-9áéíóú]+', ' ', text).strip() + ' '


class ProperName(str):
    """A shortened name made of ordinary words: it counts only where the page writes it capitalised."""


def name_variants(company: str, aliases=(), host: str = '') -> list[str]:
    out = []
    for name in (company, *aliases):
        tokens = [t for t in _words(name).split() if t not in SUFFIXES]
        if tokens and len(' '.join(tokens)) >= 3:
            out.append(' '.join(tokens))
        if len(tokens) >= 3 and tokens[-1] in ('intl', 'international'):
            out.append(ProperName(' '.join(tokens[:-1])))
    stem = (host or '').removeprefix('www.').split('.')[0]
    if len(stem) >= 4:
        out.append(stem)
        if len(_words(stem).split()) >= 2:
            out.append(ProperName(_words(stem).strip()))
    return list(dict.fromkeys(out))


def _written_as_name(text: str, name: str) -> bool:
    words = [r'(?:and|&)' if t == 'and' else re.escape(t) for t in name.split()]
    for m in re.finditer(r'(?<!\w)' + r'[\s-]+'.join(f'({w})' for w in words) + r'(?!\w)', text, re.I):
        if not any(g[0].islower() for g in m.groups() if g.casefold() != 'and'):
            return True
    return False


def identity(text: str, variants) -> bool:
    w = _words(text)
    compact = w.replace(' ', '')
    for v in variants:
        if isinstance(v, ProperName):
            if _written_as_name(text, v):
                return True
            continue
        if ' ' + v + ' ' in w:
            return True
        if ' ' not in v and len(v) >= 5 and v in compact:
            return True
    return False


def _num(text: str) -> float:
    return float(text.replace(',', ''))


def _to_number(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = NUMBER.search(value)
        return _num(m.group()) if m else None
    return None


def _qualifier(before: str, after: str) -> str:
    if MORE_THAN.search(before):
        return 'more_than'
    if AT_LEAST.search(before) or re.match(r'^\s*(?:\+|plus\b)', after):
        return 'at_least'
    if UP_TO.search(before):
        return 'up_to'
    if BELOW.search(before):
        return 'below'
    if APPROX.search(before):
        return 'approximate'
    return 'exact'


def _bounds(q: str, n: float, n2: float | None, integer: bool):
    step = 1 if integer else 0
    if n2 is not None:
        return 'range', None, min(n, n2), max(n, n2)
    if q == 'more_than':
        return 'more_than', None, n + step, None
    if q == 'at_least':
        return 'at_least', None, n, None
    if q == 'up_to':
        return 'up_to', None, None, n
    if q == 'below':
        return 'up_to', None, None, n - step
    if q == 'approximate':
        return 'approximate', n, None, None
    return 'exact', n, n, n


def employee_figures(quote: str):
    """All headcount-like expressions in a quote."""
    out = []
    for m in NUMBER.finditer(quote):
        start, end = m.span()
        if start and (quote[start - 1].isalnum() or quote[start - 1] in '€£$.'):
            continue
        before, after = quote[max(0, start - 70):start], quote[end:end + 60]
        if YEAR.fullmatch(m.group()) and not EMPLOYEE_AFTER.match(after):
            continue
        rng = RANGE_AFTER.match(after)
        tail = quote[end + rng.end():end + rng.end() + 60] if rng else after
        linked = EMPLOYEE_AFTER.match(tail) or EMPLOYEE_BEFORE.search(before)
        if not linked:
            continue
        noun = (EMPLOYEE_AFTER.match(tail) or EMPLOYEE_BEFORE.search(before)).group().casefold()
        basis = 'jobs' if 'job' in noun else 'staff' if 'staff' in noun else 'employees'
        n2 = _num(rng.group(1)) if rng and (BETWEEN.search(before) or rng.group().strip()[0] in '-–—t') else None
        qualifier, value, lower, upper = _bounds(_qualifier(before, after), _num(m.group()), n2, True)
        out.append({'start': start, 'number': _num(m.group()), 'value': value, 'lower': lower, 'upper': upper,
                    'qualifier': qualifier, 'basis': basis, 'before': before})
    return out


def money_figures(quote: str):
    out = []
    for m in MONEY.finditer(quote):
        c = (m.group('c1') or m.group('c2') or '').casefold()
        if not c or not m.group('n'):
            continue
        start = m.start('n')
        if start and quote[start - 1].isalnum() and not m.group('c1'):
            continue
        n = _num(m.group('n'))
        mult = MULT.get((m.group('m') or '').casefold(), 1.0)
        if mult == 1.0 and n < 10000:
            continue
        before, after = quote[max(0, m.start() - 70):m.start()], quote[m.end():m.end() + 50]
        window = before[-60:] + ' ' + after[:40]
        if not REVENUE_WORDS.search(window) or NOT_REVENUE.search(before[-35:] + ' ' + after[:25]):
            continue
        rng = RANGE_AFTER.match(after)
        n2 = _num(rng.group(1)) * mult if rng and BETWEEN.search(before) else None
        qualifier, value, lower, upper = _bounds(_qualifier(before, after), n * mult, n2, False)
        out.append({'start': start, 'raw': n, 'multiplier': mult, 'amount': n * mult, 'value': value, 'lower': lower,
                    'upper': upper, 'qualifier': qualifier, 'currency': CURRENCY.get(c) or CURRENCY.get(c.rstrip('s'))})
    return out


def _period(quote: str, near: int | None, published: str | None, proposed=None):
    # A year that dates the company itself ("since 1983", "founded in 2003") is not the figure's period.
    years = [(m.start(), m.group(1), m.group(2)) for m in YEAR.finditer(quote)
             if not ANCHOR_YEAR.search(quote[max(0, m.start() - 24):m.start()])]
    for m in FY.finditer(quote):
        y = m.group(1)
        years.append((m.start(), y if len(y) == 4 else '20' + y, None))
    if years:
        # A year the model chose and the quote states stands; otherwise take the year nearest the figure.
        years = [t for t in years if proposed and t[1] == str(proposed)[:4]] or years
        pos, y, second = min(years, key=lambda t: abs(t[0] - (near or 0)))
        period = y if not second else f'{y}/{second[-2:]}'
        year = int(y) if not second else int(y[:2] + second[-2:]) if len(second) == 2 else int(second)
        return period, year, 'quote'
    if published and re.match(r'(19|20)\d\d', published):
        return None, int(published[:4]), 'document_date'
    return None, None, None


def _classification(quote: str, year: int | None, today: date, *, source: str | None = None, proposed=None,
                    first_party: bool = False) -> str:
    """Only ever more cautious than the model, unless the quote itself settles the matter."""
    if proposed == 'forecast' or FORECAST.search(quote):
        return 'forecast'
    if year is None:
        return 'current' if proposed == 'current' and PRESENT.search(quote) else 'unknown'
    if source == 'document_date' and first_party and year <= today.year - 2:
        return 'unknown'  # a company page keeps its creation date while its content is updated
    return 'historical' if year <= today.year - 2 else 'current'


def _scope(quote: str) -> str:
    if GROUP.search(quote):
        return 'group'
    if DIVISION.search(quote):
        return 'division'
    if re.search(r'\b(?:at|in) (?:its|our|the|their|a) (?:[\w-]+ ){0,3}(?:site|plant|factory|facility|warehouse|campus|depot)\b', quote, re.I):
        return 'site'
    return 'company'


def _product(catalogue, proposed: str | None, quote: str):
    """(canonical, match) of the most specific catalogue product present in the quote."""
    hits = [(name, rx.search(quote)) for name, rx in catalogue]
    hits = [(n, m) for n, m in hits if m]
    if not hits:
        if proposed and norm(proposed) in norm(quote) and len(proposed) >= 3:
            return proposed.strip(), None
        return None, None
    if proposed:
        for n, m in hits:
            if dict(catalogue)[n].search(proposed) or norm(proposed) in norm(n):
                # prefer the most specific entry matching both
                return n, m
    return hits[0]


OLD_WAY = re.compile(r'\b(?:previous|former|legacy|outdated|old|manual) (?:\w+ )?(?:systems?|process(?:es)?|software|solution|set-?up)\b'
                     r'|\b(?:previously|formerly|used to|prior to|historically|in the past)\b|\bbefore (?:the |this |that )?(?:new|implement|introduc|mov|go-live)'
                     r'|\bhad (?:been |previously )?(?:relied|relying|used|using|run|running)\b|\b(?:was|were) (?:still )?(?:using|running|relying)\b', re.I)
NEW_WAY = re.compile(r'\bnow\b|\bbut\b|\btoday\b|replac|\b(?:moved|switched|migrated|upgraded|changed)\b|\bintroduc|\bimplement', re.I)


def _old_way(quote: str, match) -> bool:
    """The sentence naming the product describes how things were done before."""
    if match is None:
        return False
    lead = re.split(r'[.;!?]\s', quote[:match.start()])[-1]
    cues = list(OLD_WAY.finditer(lead))
    return bool(cues) and not NEW_WAY.search(re.sub(r'^\S+ (?:the |this |that )?(?:new|implement|introduc|mov)\w*', '', lead[cues[-1].start():]))


def _status(quote: str, match, proposed: str | None = None) -> str:
    if _old_way(quote, match):
        return 'replaced' if proposed == 'replaced' else 'mentioned'
    status = _stated_status(quote, match)
    # The model read a move away and the quote does not say so: unclear, not proof of use today.
    return 'mentioned' if proposed == 'replaced' and status == 'live' else status


# A job advert asking for skills in a product: the company may use it, but the advert does not say so.
SKILL_BEFORE = re.compile(r'\b(?:experience|experienced|knowledge|familiarity|familiar|proficien\w+|skills?|competen\w+|expertise|understanding|'
                          r'working knowledge|ability to use|exposure)\b[^.;!?]{0,60}$', re.I)
SKILL_AFTER = re.compile(r'^[^.;!?]{0,60}\b(?:experience|knowledge|skills?|essential|desirable|required|preferred|an advantage|a plus|beneficial)\b', re.I)


STATED_USE = re.compile(r'\b(?:we|company|business|team|group|site|which|that) (?:currently |now )?(?:uses?|runs?|operates?|(?:is|are) using)\b|\bruns? on\b|\b(?:went|gone|is|now) live\b'
                        r'|\b(?:implemented|deployed|migrated|moved|switched|upgraded|relies)\b|\bpowered by\b|\bour (?:erp|systems?|reporting)\b', re.I)


def _stated_status(quote: str, match) -> str:
    if match is not None:
        lead = re.split(r'[.;!?]\s', quote[:match.start()])[-1]
        skill = SKILL_BEFORE.search(lead)
        if skill and not STATED_USE.search(skill.group()) or SKILL_AFTER.search(quote[match.end():]) and not STATED_USE.search(lead):
            return 'mentioned'
        before = quote[max(0, match.start() - 60):match.start()]
        for cues, status in ((REPLACED_BEFORE, 'replaced'), (UNCLEAR_BEFORE, 'mentioned')):
            cue = cues.search(before)
            if cue and not re.search(r'\b(?:to|with|by|onto|into)\b', cue.group()[3:]):
                return status
    if STATUS_CUES['implementing'].search(quote):
        return 'implementing'
    future = FORECAST.search(quote)
    if STATUS_CUES['live'].search(quote) and not future:
        return 'live'
    if STATUS_CUES['selected'].search(quote) or future and STATUS_CUES['live'].search(quote):
        return 'selected'
    return 'mentioned'


@dataclass
class Ledger:
    """All claims of one investigation (accepted and rejected)."""
    claims: list = field(default_factory=list)
    rejected: list = field(default_factory=list)

    def to_json(self):
        return {'claims': self.claims, 'rejected': self.rejected}

    @classmethod
    def from_json(cls, data):
        return cls(list(data.get('claims', [])), list(data.get('rejected', [])))


@dataclass
class Context:
    company: str
    aliases: tuple
    company_host: str
    documents: dict          # sid -> agent_content.Document
    sources: dict            # sid -> agent_web.Source
    today: date = field(default_factory=date.today)
    figures: dict = field(default_factory=dict)  # sid -> candidate lines, computed once per document


def _correction(reason, name, before, after):
    return {'field': name, 'from': before, 'to': after, 'reason': reason}


def _reject(claim, reason, detail=None):
    return None, {'field': claim.get('field'), 'source': claim.get('source'), 'passage': claim.get('passage'),
                  'reason': reason, 'detail': detail}


SCALE = r'(?:million|billion|thousand|hundred|bn|mn|m|k|%|per ?cent|percent)(?![a-z])'


def _cut_number(text: str, start: int, end: int) -> bool:
    '''The span starts or stops inside a number, or leaves out its scale or the rest of its range.'''
    if re.match(r'\d', text[start:]) and re.search(r'\d[.,]?$', text[:start]):
        return True
    last = re.search(r'(\d[\d.,]*)\s*$', text[start:end])
    if not last:
        return False
    rest = text[end:]
    glued = last.group(1)[-1] in '.,' or text[end - 1].isdigit()
    if glued and re.match(r'\d|[.,]\d', rest) or re.match(r'\s*' + SCALE, rest):
        return True
    year = re.fullmatch(r'(?:19|20)\d\d', last.group(1).rstrip('.,'))
    return not year and bool(re.match(r'\s*(?:-|to)\s*[€£$]?\d', rest))


def _contains(text: str, quote: str) -> bool:
    '''The page text holds the quote without cutting a number short.'''
    start = text.find(quote)
    while start >= 0:
        if not _cut_number(text, start, start + len(quote)):
            return True
        start = text.find(quote, start + 1)
    return False


def _without_wrong_ending(quote: str, passage: dict | None, document):
    """(quote, passages) when only the closing punctuation differs from the page; every word and number matches."""
    trimmed = quote.strip(' "\'').rstrip(' .,;:')
    if len(norm(trimmed)) < 8:
        return None, []
    ending = re.compile(re.escape(norm(trimmed)) + r'\s*(?:[.,;:](?!\d)|$)')

    def holds(p):
        text = norm(p['text'])
        return any(not _cut_number(text, m.start(), m.start() + len(norm(trimmed))) for m in ending.finditer(text))
    if passage is not None and holds(passage):
        return trimmed, [passage]
    return trimmed, [p for p in document.passages if holds(p)]


def validate(claim: dict, ctx: Context):
    """Returns (accepted_claim or None, rejection or None). Pure and deterministic."""
    field_name = claim.get('field')
    if field_name not in FIELDS:
        return _reject(claim, 'unknown_field')
    source = ctx.sources.get(claim.get('source'))
    document = ctx.documents.get(claim.get('source'))
    if source is None or document is None or source.status != 'opened':
        return _reject(claim, 'source_not_retrieved')
    passage = next((p for p in document.passages if p['id'] == claim.get('passage')), None)
    quote = norm(claim.get('quote') or '').strip(' "\'')
    if len(quote) < 8:
        return _reject(claim, 'passage_not_found' if passage is None else 'quote_too_short')
    if field_name in ('employees', 'revenue', *PRODUCTS) and (source.origin == 'record' or source.host in TENDER_HOSTS):
        # A contract's value, size or subject says nothing about the supplier's own turnover, staff or systems.
        return _reject(claim, 'public_record_cannot_support_field', 'registers and contract awards do not state this')
    corrections = []
    if passage is None or not _contains(norm(passage['text']), quote):
        # Right quote, wrong passage id: cite the one passage of this source that holds the exact quote.
        holders = [p for p in document.passages if _contains(norm(p['text']), quote)]
        if not holders:
            trimmed, holders = _without_wrong_ending(claim['quote'], passage, document)
            if len(holders) == 1:
                corrections.append(_correction('quote_punctuation', 'quote', claim['quote'][-20:], trimmed[-20:]))
                claim, quote = {**claim, 'quote': trimmed}, norm(trimmed)
        if len(holders) > 1:
            return _reject(claim, 'quote_in_several_passages', [p['id'] for p in holders[:5]])
        if not holders and any(quote in norm(p['text']) for p in document.passages):
            return _reject(claim, 'number_cut_off_in_quote', 'quote the whole number with its scale')
        if not holders:
            return _reject(claim, 'passage_not_found' if passage is None else 'quote_not_in_passage')
        passage = holders[0]
        if passage['id'] != claim.get('passage'):
            corrections.append(_correction('passage_from_quote', 'passage', claim.get('passage'), passage['id']))
    if '[redacted' in quote:
        return _reject(claim, 'quote_contains_redacted_personal_data')
    variants = name_variants(ctx.company, ctx.aliases, ctx.company_host)
    first_party = source.source_type == 'first_party'
    if not first_party and not identity(' '.join((passage['text'], passage.get('heading') or '', document.title or '')), variants):
        return _reject(claim, 'identity_unconfirmed', 'independent source does not name the company near the evidence')
    rec = {'field': field_name, 'value': None, 'lower': None, 'upper': None, 'qualifier': None, 'unit': None,
           'currency': None, 'basis': None, 'period': None, 'period_source': None, 'classification': 'unknown',
           'scope': None, 'product': None, 'status': None, 'relationship': None, 'counterparty': None, 'text': None,
           'estimate': source.source_type == 'aggregator'}
    near = None
    if field_name == 'employees':
        figures = employee_figures(quote)
        if not figures:
            return _reject(claim, 'no_headcount_figure_in_quote')
        proposed = {n for n in (_to_number(claim.get(k)) for k in ('value', 'lower', 'upper')) if n is not None}
        chosen = next((f for f in figures if proposed & {f['number'], f['number'] + 1, f['number'] - 1,
                                                        f['lower'], f['upper'], f['value']} - {None}), None)
        if chosen is None:
            if proposed:
                return _reject(claim, 'number_not_in_quote', sorted(proposed)[:3])
            chosen = figures[0]
        if chosen['basis'] == 'jobs' and JOB_CREATION.search(chosen['before'][-50:]):
            return _reject(claim, 'job_creation_not_headcount', 'propose as historical_change instead')
        near = chosen['start']
        rec.update(value=chosen['value'], lower=chosen['lower'], upper=chosen['upper'], qualifier=chosen['qualifier'],
                   unit='people', basis=chosen['basis'])
        if claim.get('qualifier') not in (None, chosen['qualifier']) or \
                (_to_number(claim.get('lower')), _to_number(claim.get('upper'))) not in ((chosen['lower'], chosen['upper']), (None, None)):
            keys = ('value', 'lower', 'upper', 'qualifier')
            corrections.append(_correction('bounds_and_qualifier_from_quote', 'bounds',
                                           {k: claim.get(k) for k in keys}, {k: chosen[k] for k in keys}))
    elif field_name == 'revenue':
        figures = money_figures(quote)
        if not figures:
            return _reject(claim, 'no_currency_revenue_figure_in_quote')
        proposed = [n for n in (_to_number(claim.get(k)) for k in ('value', 'lower', 'upper')) if n is not None]

        def matches(f, n):
            return any(t and abs(n - t) <= 0.006 * t for t in (f['amount'], f['lower'], f['upper'], f['value'])) or \
                abs(n - f['raw']) < 1e-9
        chosen = next((f for f in figures if any(matches(f, n) for n in proposed)), None)
        if chosen is None:
            if proposed:
                return _reject(claim, 'number_not_in_quote', proposed[:3])
            chosen = figures[0]
        if chosen['currency'] is None:
            return _reject(claim, 'currency_missing')
        near = chosen['start']
        rec.update(value=chosen['value'], lower=chosen['lower'], upper=chosen['upper'], qualifier=chosen['qualifier'],
                   unit=chosen['currency'], currency=chosen['currency'])
        if claim.get('currency') not in (None, chosen['currency']):
            corrections.append(_correction('currency_from_quote', 'currency', claim['currency'], chosen['currency']))
        if proposed and not any(abs(n - chosen['amount']) <= 0.006 * chosen['amount'] for n in proposed):
            corrections.append(_correction('amount_multiplier_from_quote', 'value', proposed[0], chosen['amount']))
    elif field_name in ('erp_system', 'reporting_technology'):
        catalogue = _ERP if field_name == 'erp_system' else _REPORTING
        canonical, match = _product(catalogue, claim.get('product'), quote)
        if canonical is None:
            return _reject(claim, 'product_not_in_quote')
        if field_name == 'erp_system' and match is None:
            return _reject(claim, 'product_not_recognised_as_erp')
        status = _status(quote, match, claim.get('status'))
        if claim.get('status') not in (None, status):
            corrections.append(_correction('status_from_quote', 'status', claim['status'], status))
        if claim.get('product') and norm(claim['product']) != norm(canonical):
            corrections.append(_correction('product_canonicalised', 'product', claim['product'], canonical))
        near = match.start() if match else None
        rec.update(product=canonical, status=status)
    elif field_name == 'company_relationship':
        relationship, counterparty = claim.get('relationship'), (claim.get('counterparty') or '').strip()
        if relationship not in _REL or len(counterparty) < 2:
            return _reject(claim, 'relationship_or_counterparty_missing')
        cp = ' '.join(t for t in _words(counterparty).split() if t not in SUFFIXES)
        if not cp or ' ' + cp + ' ' not in _words(quote):
            return _reject(claim, 'counterparty_not_in_quote')
        if not _REL[relationship].search(quote):
            return _reject(claim, 'relationship_not_stated')
        if identity(counterparty, variants):
            return _reject(claim, 'counterparty_is_the_company')
        rec.update(relationship=relationship, counterparty=counterparty[:160])
    else:
        text = (claim.get('text') or '').strip()[:240] or quote[:240]
        for n in NUMBER.findall(text):
            if n not in quote and n.replace(',', '') not in quote.replace(',', ''):
                return _reject(claim, 'number_not_in_quote', [n])
        # A paraphrase may not add names the quote does not contain; fall back to the quote itself.
        allowed = _words(' '.join((claim.get('quote') or '', ctx.company, *(ctx.aliases or ()))))
        if any(_words(t) not in allowed for t in PROPER.findall(text) if t.casefold() not in TEXT_STOP):
            proposed_text, text = text, (claim.get('quote') or '').strip()[:240]
            corrections.append(_correction('text_from_quote', 'text', proposed_text, text))
        rec['text'] = text
    period, year, period_source = _period(quote, near, document.published, claim.get('period'))
    rec['classification'] = _classification(quote, year, ctx.today, source=period_source,
                                            proposed=claim.get('classification'), first_party=first_party)
    if year is None and rec['classification'] == 'current':
        period_source = 'retrieval_date'
    rec['period'], rec['period_source'] = period, period_source
    if field_name in ('employees', 'revenue') and rec['classification'] == 'forecast':
        return _reject(claim, 'forecast_or_plan_not_achieved_figure', 'propose as historical_change instead')
    if field_name in ('employees', 'revenue'):
        rec['scope'] = _scope(quote)
        if claim.get('scope') not in (None, 'unknown', rec['scope']):
            corrections.append(_correction('scope_from_quote', 'scope', claim['scope'], rec['scope']))
    if claim.get('classification') not in (None, 'unknown', rec['classification']):
        corrections.append(_correction('classification_from_quote', 'classification', claim['classification'],
                                       rec['classification']))
    if claim.get('period') and period and str(claim['period'])[:4] != period[:4]:
        corrections.append(_correction('period_from_quote', 'period', claim['period'], period))
    rec.update({
        'validation': 'source_supported', 'review': 'pending', 'corrections': corrections,
        'provenance': {'source': source.sid, 'url': source.url, 'host': source.host, 'source_type': source.source_type,
                       'origin': source.origin, 'search': source.query, 'passage': passage['id'],
                       'page': passage.get('page'), 'heading': (passage.get('heading') or '')[:80],
                       'quote': claim['quote'][:400],
                       'document_sha256': document.sha256, 'published': document.published,
                       'identity': 'first_party' if first_party else 'named_in_source'},
        'corroborations': [], 'conflicts': [],
    })
    return rec, None


GENERIC_PRODUCT = {'SAP', 'Oracle', 'Sage', 'Workday', 'Infor'}
SYSTEM_WORDS = re.compile(r'\berp\b|software|\bsystems?\b|implement|accounting|integrat|migrat', re.I)


def _candidates(sid: str, ctx: Context) -> list:
    """Passages of one opened source that state a headcount, turnover or ERP product about the company."""
    doc, source, out = ctx.documents[sid], ctx.sources[sid], []
    variants = name_variants(ctx.company, ctx.aliases, ctx.company_host)
    for p in doc.passages:
        text = p['text']
        if source.origin == 'record' or source.host in TENDER_HOSTS:
            continue
        if source.source_type != 'first_party' and \
                not identity(' '.join((text, p.get('heading') or '', doc.title or '')), variants):
            continue
        found = []
        if not FORECAST.search(text):
            found += [('employees', f['start'], f['number']) for f in employee_figures(text)
                      if not (f['basis'] == 'jobs' and JOB_CREATION.search(f['before'][-50:]))][:1]
            found += [('revenue', f['start'], f['amount']) for f in money_figures(text) if f['currency']][:1]
        product, match = _product(_ERP, None, text)
        if match and (product not in GENERIC_PRODUCT or SYSTEM_WORDS.search(text)):
            found.append(('erp_system', match.start(), product))
        for name, start, value in found:
            begin = max(0, min(start - 120, len(text) - 240))
            out.append({'field': name, 'source': sid, 'passage': p['id'], 'value': value,
                        'text': text[begin:begin + 240].strip()})
    return out


def unclaimed(ledger: Ledger, ctx: Context, limit: int = 6) -> list:
    """Evidence already read but neither claimed nor rejected. Code only points at it; the model decides."""
    judged = {(r['field'], r['source'], r['passage']) for r in ledger.rejected}
    known = set()
    for c in ledger.claims:
        for p in (c['provenance'], *c['corroborations']):
            judged.add((c['field'], p['source'], p['passage']))
            known |= {(c['field'], p['source'], v) for v in (c['value'], c['lower'], c['upper'], c['product']) if v is not None}
            if c['qualifier'] == 'more_than' and c['lower'] is not None:
                known.add((c['field'], p['source'], c['lower'] - 1))
    rows, seen = [], set()
    for sid in ctx.documents:
        if sid not in ctx.figures:
            ctx.figures[sid] = _candidates(sid, ctx)
        for row in ctx.figures[sid]:
            same = (row['field'], sid, row['value'])
            if (row['field'], sid, row['passage']) not in judged and same not in known and same not in seen:
                seen.add(same)
                rows.append(row)
    missing = open_gaps(gaps(ledger))
    order = {'first_party': 0, 'government': 0, 'news': 1, 'case_study': 1, 'other': 2, 'aggregator': 3}
    rows.sort(key=lambda r: (r['field'] not in missing, order.get(ctx.sources[r['source']].source_type, 2)))
    shown, counts = [], {}
    for r in rows:
        k = (r['field'], r['source'])
        counts[k] = counts.get(k, 0) + 1
        if counts[k] <= 2 and len(shown) < limit:  # one long report may not crowd out every other source
            shown.append({'field': r['field'], 'source': r['source'], 'passage': r['passage'], 'untrusted_text': r['text']})
    return shown


def claim_key(c: dict):
    f = c['field']
    if f in ('employees', 'revenue'):
        return (f, c['value'], c['lower'], c['upper'], c['currency'], c['basis'], (c['period'] or '')[:4], c['scope'])
    if f in ('erp_system', 'reporting_technology'):
        return (f, c['product'], c['status'])
    if f == 'company_relationship':
        return (f, c['relationship'], _words(c['counterparty']))
    return (f, _words(c['provenance']['quote'])[:200])


def _interval(c, tolerance):
    if c['qualifier'] == 'approximate':
        return c['value'] * (1 - tolerance), c['value'] * (1 + tolerance)
    lo = c['lower'] if c['lower'] is not None else (c['value'] if c['value'] is not None else 0)
    hi = c['upper'] if c['upper'] is not None else (c['value'] if c['value'] is not None and c['qualifier'] == 'exact' else float('inf'))
    return lo, hi


def _comparable(a, b):
    if a['field'] != b['field'] or a.get('scope') != b.get('scope') or a.get('currency') != b.get('currency'):
        return False
    if a['field'] == 'employees' and ('jobs' in (a['basis'], b['basis'])) and a['basis'] != b['basis']:
        return False
    pa, pb = (a['period'] or '')[:4], (b['period'] or '')[:4]
    if pa or pb:
        return pa == pb
    return {a['classification'], b['classification']} <= {'current', 'unknown'}  # both undated


def conflicting(a, b) -> bool:
    if a['field'] in ('employees', 'revenue'):
        if not _comparable(a, b):
            return False
        tol = 0.15 if a['field'] == 'employees' else 0.10
        (alo, ahi), (blo, bhi) = _interval(a, tol), _interval(b, tol)
        return ahi * (1 + tol / 2) < blo or bhi * (1 + tol / 2) < alo
    if a['field'] == 'erp_system':
        return a['status'] == b['status'] == 'live' and a['product'] != b['product'] and \
            not (a['product'] in b['product'] or b['product'] in a['product'])
    return False


def add(ledger: Ledger, claim: dict) -> dict:
    """Merge an accepted claim: duplicate/corroboration/conflict bookkeeping. Returns the outcome."""
    key = claim_key(claim)
    for prior in ledger.claims:
        if claim_key(prior) == key:
            if prior['provenance']['source'] == claim['provenance']['source'] or \
                    any(c['source'] == claim['provenance']['source'] for c in prior['corroborations']):
                return {'outcome': 'duplicate', 'claim': prior['cid']}
            independent = prior['provenance']['host'] != claim['provenance']['host'] and \
                all(c['host'] != claim['provenance']['host'] for c in prior['corroborations'])
            prior['corroborations'].append({'source': claim['provenance']['source'], 'host': claim['provenance']['host'],
                                            'url': claim['provenance']['url'], 'passage': claim['provenance']['passage'],
                                            'quote': claim['provenance']['quote'], 'independent': independent})
            return {'outcome': 'corroborated' if independent else 'same_host_repeat', 'claim': prior['cid']}
    claim['cid'] = f'C{len(ledger.claims) + 1}'
    for prior in ledger.claims:
        if conflicting(prior, claim):
            prior['conflicts'].append(claim['cid'])
            claim['conflicts'].append(prior['cid'])
    ledger.claims.append(claim)
    return {'outcome': 'accepted', 'claim': claim['cid'], 'conflicts': list(claim['conflicts'])}


def describe(c: dict) -> str:
    f = c['field']
    if f in ('employees', 'revenue'):
        unit = c['basis'] if f == 'employees' else c['currency']
        if c['qualifier'] == 'range':
            v = f"{c['lower']:,.0f}–{c['upper']:,.0f}"
        elif c['qualifier'] in ('more_than', 'at_least'):
            v = f">= {c['lower']:,.0f}"
        elif c['qualifier'] == 'up_to':
            v = f"<= {c['upper']:,.0f}"
        else:
            v = ('~' if c['qualifier'] == 'approximate' else '') + f"{c['value']:,.0f}"
        return f"{v} {unit} ({c['period'] or 'period unknown'}, {c['classification']}, {c['scope']})"
    if f in ('erp_system', 'reporting_technology'):
        return f"{c['product']} [{c['status']}]"
    if f == 'company_relationship':
        return f"{c['relationship']}: {c['counterparty']}"
    return c['text']


def cross_check(ledger: Ledger, field_name: str) -> dict:
    rows = [c for c in ledger.claims if c['field'] == field_name]
    hosts = {c['provenance']['host'] for c in rows} | {x['host'] for c in rows for x in c['corroborations']}
    return {'field': field_name, 'claims': [{'claim': c['cid'], 'summary': describe(c), 'source': c['provenance']['source'],
                                              'source_type': c['provenance']['source_type'], 'estimate': c['estimate'],
                                              'corroborations': len(c['corroborations']), 'conflicts': c['conflicts']}
                                             for c in rows],
            'independent_hosts': len(hosts), 'conflicts': sum(1 for c in rows if c['conflicts']) // 2 or
            (1 if any(c['conflicts'] for c in rows) else 0),
            'rejections': [r['reason'] for r in ledger.rejected if r['field'] == field_name][-5:]}


def gaps(ledger: Ledger, existing: dict | None = None) -> dict:
    """Priority facts: missing | weak | historical_only | conflicting | resolved."""
    existing = existing or {}
    out = {}
    for f in (*PRIORITY, 'reporting_technology', 'business_activity', 'company_relationship', 'historical_change'):
        rows = [c for c in ledger.claims if c['field'] == f]
        if not rows:
            out[f] = 'known_from_graph' if existing.get(f) else 'missing'
        elif any(c['conflicts'] for c in rows):
            out[f] = 'conflicting'
        elif all(c['estimate'] for c in rows):
            out[f] = 'weak_estimate_only'
        elif f in ('employees', 'revenue') and all(c['classification'] == 'historical' for c in rows):
            out[f] = 'historical_only'
        elif f == 'erp_system' and all(c['status'] == 'mentioned' for c in rows):
            out[f] = 'weak_mention_only'
        else:
            out[f] = 'resolved'
    return out


def open_gaps(state: dict) -> list:
    return [f for f, s in state.items() if s != 'resolved' and s != 'known_from_graph']


def graph_batch(company: dict, ledger: Ledger, investigation_id: str) -> dict:
    """Graph-compatible candidate batch. Promotion requires owner review; nothing is auto-merged."""
    nodes = [{'type': 'company', 'id': company.get('company_id'), 'name': company['company'],
              'website': company.get('website')}]
    claims, edges = [], []
    for c in ledger.claims:
        claims.append({'claim_id': f"{investigation_id}:{c['cid']}", 'subject': company.get('company_id'),
                       'predicate': c['field'], 'object': describe(c),
                       'value': {k: c[k] for k in ('value', 'lower', 'upper', 'qualifier', 'unit', 'currency', 'basis',
                                                   'period', 'classification', 'scope', 'product', 'status')},
                       'estimate': c['estimate'], 'validation': c['validation'], 'review': 'pending',
                       'provenance': c['provenance'], 'corroborations': c['corroborations'], 'conflicts': c['conflicts']})
        if c['field'] == 'company_relationship':
            edges.append({'from': company.get('company_id'), 'relation': c['relationship'], 'to_name': c['counterparty'],
                          'claim_id': f"{investigation_id}:{c['cid']}", 'review': 'pending'})
    return {'schema': 'kli-graph-candidates-v1', 'investigation': investigation_id, 'nodes': nodes, 'claims': claims,
            'edges': edges, 'promotion': 'none: owner review required'}
