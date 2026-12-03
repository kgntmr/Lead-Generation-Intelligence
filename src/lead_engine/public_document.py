"""Bounded text extraction for approved public documents.

No Office applications, macro execution, embedded files or external XML
resolution. Only document body/slide text is read from Open XML packages.
"""
import csv,io,re,zipfile
from xml.etree import ElementTree as ET

MAX_BYTES=10_000_000
MAX_TEXT=200_000
W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
P='http://schemas.openxmlformats.org/presentationml/2006/main'

def kind(raw):
    if len(raw)>MAX_BYTES:raise ValueError('Document size limit')
    if raw.startswith(b'%PDF-'):return 'pdf'
    if raw.startswith(b'PK\x03\x04'):return 'office_xml'
    if raw.lstrip(b'\xef\xbb\xbf \r\n\t').startswith(b'<'):return 'html'
    return 'text'

def office_blocks(raw):
    if len(raw)>MAX_BYTES:raise ValueError('Document size limit')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            infos=z.infolist()
            if len(infos)>500 or sum(i.file_size for i in infos)>30_000_000:raise ValueError('Office package limit')
            names=[i.filename for i in infos]
            if len(set(names))!=len(names) or any('vbaproject' in n.casefold() or n.casefold().endswith('.bin') for n in names):raise ValueError('Active or ambiguous Office package')
            def tree(name):
                info=z.getinfo(name)
                if info.file_size>2_000_000 or info.flag_bits&1:raise ValueError('Office part limit')
                with z.open(info) as part:data=part.read(2_000_001)
                if len(data)>2_000_000 or b'\x00' in data or re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',data,re.I):raise ValueError('Unsafe XML')
                return ET.fromstring(data)
            if '[Content_Types].xml' not in names:raise ValueError('Not an Office document')
            out=[]
            if 'word/document.xml' in names:
                root=tree('word/document.xml')
                body=root.find('{'+W+'}body')
                if body is None:raise ValueError('No document body')
                # Keep paragraphs as distinct records; do not borrow channels
                # between unrelated paragraphs or across table boundaries.
                lines=[]
                for para in body.iter('{'+W+'}p'):
                    if any(x.tag in {'{'+W+'}vanish','{'+W+'}webHidden'} for x in para.iter()):continue
                    value=''.join(t.text or '' for t in para.iter('{'+W+'}t'))
                    if value:lines.append(value)
                    if len(lines)>3000:raise ValueError('Paragraph limit')
                out=[('DOCX body','\n'.join(lines))]
            else:
                slides=[n for n in names if re.fullmatch(r'ppt/slides/slide[1-9]\d*\.xml',n)]
                if not slides or len(slides)>40:raise ValueError('Unsupported Office package or slide limit')
                for name in sorted(slides,key=lambda n:int(re.search(r'(\d+)\.xml$',n)[1])):
                    root=tree(name)
                    if root.get('show')=='0':continue
                    for i,shape in enumerate(root.iter('{'+P+'}sp'),1):
                        if any(v.get('hidden') in {'1','true'} for v in shape.iter('{'+P+'}cNvPr')):continue
                        lines=[''.join(t.text or '' for t in para.iter('{'+A+'}t')) for para in shape.iter('{'+A+'}p')]
                        if any(lines):out.append((name+f' shape {i}','\n'.join(lines)))
                        if len(out)>1000:raise ValueError('Slide shape limit')
            if sum(len(t) for _,t in out)>MAX_TEXT:raise ValueError('Document text limit')
            return out
    except (zipfile.BadZipFile,RuntimeError,ET.ParseError,KeyError) as exc:raise ValueError('Invalid Office package') from exc

def text_blocks(raw):
    if len(raw)>MAX_BYTES:raise ValueError('Document size limit')
    try:s=raw.decode('utf-8-sig')
    except UnicodeError:raise ValueError('Unsupported document encoding') from None
    if len(s)>MAX_TEXT or any(ord(x)<32 and x not in '\r\n\t' for x in s):raise ValueError('Invalid text document')
    return [('plain text',s)]

def blocks(raw):
    t=kind(raw)
    if t=='office_xml':
        from .document_sandbox import parse_document
        return parse_document(raw,'office_xml')
    if t=='text':return text_blocks(raw)
    if t=='pdf':
        from .contact_documents import pdf_blocks
        return pdf_blocks(raw)
    raise ValueError('HTML uses the existing structured parser')

def csv_records(text):
    """Explicit header-based directory, not arbitrary comma-separated prose."""
    try:
        reader=csv.DictReader(io.StringIO(text))
        fields=reader.fieldnames or []
        if not fields or len(fields)>20 or len(set(fields))!=len(fields):return
        mapping={x.strip().casefold().replace(' ','_'):x for x in fields}
        if len(mapping)!=len(fields) or not {'name','title','company'}<=set(mapping):return
        if not set(mapping)<={'name','title','company','work_email','business_unit','region'}:return
        for i,row in enumerate(reader,2):
            if i>1000:break
            if None in row or any(not isinstance(v,str) or len(v)>300 or '\n' in v or '\r' in v for v in row.values()):continue
            yield i,{k:row[v].strip() for k,v in mapping.items()}
    except csv.Error:return
