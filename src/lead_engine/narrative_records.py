"""Bounded explicit narrative and labelled-record extraction.

The parser never scans a whole document for a name/address association.
It requires a single explicit employer/role/name record and rejects historical,
ambiguous and multi-address context. Raw paragraphs are not persisted.
"""
import re
from .store import legal_name

HISTORICAL=re.compile(r'\b(?:former|formerly|retired|previously|was|ex[- ]|stepped down|resigned|left the company|until\s+\d{4})\b',re.I)
LABEL=re.compile(r'^(name|speaker|contact person|job title|title|role|employer|company|organisation|organization|department|business unit|region|work email|email)\s*:\s*(.{1,180})$',re.I)
KEYS={'name':'name','speaker':'name','contact person':'name','job title':'title','title':'title','role':'title','employer':'employer','company':'employer','organisation':'employer','organization':'employer','department':'business_unit','business unit':'business_unit','region':'region','work email':'email','email':'email'}

def labelled(lines):
    vals={}
    for line in lines:
        m=LABEL.fullmatch(line.strip())
        if not m:return None
        field=KEYS[m[1].casefold()]
        if field in vals:return None
        vals[field]=m[2].strip()
    return vals if {'name','title','employer'}<=set(vals) else None

def records(lines,company,aliases=()):
    """Yield explicit sentence or separated labelled blocks with exact locators."""
    names=sorted({x for x in (company,*aliases) if isinstance(x,str) and 2<=len(x)<=200},key=len,reverse=True)
    if not names:return
    company_re='(?:'+'|'.join(re.escape(x) for x in names)+')'
    name=r"(?P<name>[^\W\d_]+(?:[-'’][^\W\d_]+)*\.?(?:\s+[^\W\d_]+(?:[-'’][^\W\d_]+)*\.?){1,4})"
    title=r'(?P<title>[^@<>\r\n;,]{2,100}?)'
    patterns=[
        re.compile(r'^'+name+r'\s+(?:is|serves as|has been appointed)\s+(?:the\s+)?'+title+r'\s+(?:at|of|for)\s+(?P<employer>'+company_re+r')(?P<tail>(?:[.;]\s*(?:Work\s+)?Email\s*:\s*[^;\s]+)?)[.]?$',re.I),
        re.compile(r'^'+name+r',\s*'+title+r',\s*(?P<employer>'+company_re+r')(?P<tail>(?:[.;]\s*(?:Work\s+)?Email\s*:\s*[^;\s]+)?)[.]?$',re.I)
    ]
    n=0;i=0
    while i<min(len(lines),3000) and n<20:
        line=' '.join(lines[i].split());start=i;i+=1
        if not line or len(line)>500 or HISTORICAL.search(line):continue
        if LABEL.fullmatch(line) and KEYS[LABEL.fullmatch(line)[1].casefold()]=='name':
            block=[line]
            while i<min(len(lines),3000) and len(block)<9:
                candidate=' '.join(lines[i].split());m=LABEL.fullmatch(candidate)
                if not m or KEYS[m[1].casefold()]=='name':break
                block.append(candidate);i+=1
            val=labelled(block)
            if val and not HISTORICAL.search(' '.join(block)) and legal_name(val['employer']) in {legal_name(x) for x in names}:
                n+=1;yield val,start+1,i,'labelled_record'
            continue
        for p in patterns:
            m=p.fullmatch(line)
            if not m:continue
            val={k:m[k].strip() for k in ('name','title','employer')}
            tail=m['tail']
            if tail:
                val['email']=tail.split(':',1)[1].strip().rstrip('.')
            n+=1;yield val,start+1,i,'explicit_sentence'
            break
