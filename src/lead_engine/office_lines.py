"""Offline recovery of explicitly labelled Irish office lines from team directories."""
from collections import defaultdict
import re
from .contact_export import fixed_line
from .contact_documents import plausible_name

DIRECT = re.compile(
    r'\b(?:direct(?: dial| phone| line| telephone)?|DDI|office line)\s*[:\-]?\s*'
    r'((?:\+353|00353|0)[\d ()-]{6,19}\d)(?:\s*(?:ext\.?|x)\s*(\d{1,5}))?', re.I)


def office_line(block):
    lines=set()
    for match in DIRECT.finditer(block):
        if re.search(r'(?:fax|reception|switchboard|mobile|general)\s*[:/-]?\s*$',block[:match.start()],re.I):
            continue
        line=fixed_line(match[1])
        if line:
            lines.add(line[0]+(' ext '+match[2] if match[2] else ''))
    return next(iter(lines)) if len(lines)==1 else ''


def directory_candidates(pages):
    """Heading, role and labelled direct line in the same short record.
    Drop repeated switchboards and ambiguous people across the entire batch.
    """
    by_person=defaultdict(dict)
    by_line=defaultdict(set)
    general=set()
    for page in pages:
        text=page['excerpt'].replace('**','').replace('\\+','+').replace('[+','+')
        general.update(switchboards(text))
        blocks=re.split(r'(?m)^\s*#{2,6}\s+',text[:100000])
        for block in blocks[1:501]:
            lines=[s.strip() for s in block.splitlines() if s.strip()]
            if len(lines)<3 or not plausible_name(lines[0]):
                continue
            name,title=lines[:2]
            if len(title)>120 or not re.search('[a-zA-Z]',title) or re.search(r'[@\d]|https?:',title):
                continue
            # Only consume contiguous contact fields, never a following unheaded bio.
            fields=[]
            for field in lines[2:7]:
                if not re.match(r'^(?:Direct\b|DDI\b|Office line|Mobile:|Email:)',field,re.I):
                    break
                fields.append(field)
            phone=office_line(' '.join(fields))
            if not phone:
                continue
            by_line[phone.split(' ext ')[0]].add(name.casefold())
            by_person[name.casefold()][phone]=dict(name=name,title=title,phone=phone,
                source=page['url'],status='published_direct_line_pending_review')
    return [row for options in by_person.values() if len(options)==1
            for number,row in options.items() if len(by_line[number.split(' ext ')[0]])==1 and number.split(' ext ')[0] not in general]


def switchboards(text):
    """General company labels veto a direct claim, including in a different section."""
    numbers = set()
    for match in re.finditer(
            r'\b(?:reception|main (?:line|office)|head office|switchboard|company phone|'
            r'general enquiries|customer service)\s*[:\-]?\s*(?:tel(?:ephone)?\s*:?\s*)?'
            r'((?:\+353|00353|0)[\d ()-]{6,19}\d)', text, re.I):
        parsed = fixed_line(match[1])
        if parsed:
            numbers.add(parsed[0])
    return numbers


def suppress_shared(people, text):
    owners = defaultdict(set)
    general = switchboards(text)
    for row in people:
        if row.get('phone'):
            owners[row['phone'].split(' ext ')[0]].add(row['name'].casefold())
    for row in people:
        phone = row.get('phone')
        if phone and (phone.split(' ext ')[0] in general or len(owners[phone.split(' ext ')[0]]) != 1):
            row['phone'] = None
