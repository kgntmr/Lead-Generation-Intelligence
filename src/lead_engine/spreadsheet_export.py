"""Native, formula-safe Office Open XML workbook from the reviewed export projection.

No local computer, model-generated cell data, external links, macros or formulas.
Use explicit inline strings so Excel/ONLYOFFICE/Google Sheets preserve text.
"""
import io, math, re, zipfile
from xml.sax.saxutils import escape
from .contact_export import FIELDS

MIME='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
XML='<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
MAX_ROWS=600
MAX_CELL=32767
MAX_BYTES=10*1024*1024
_NUMERIC={'company_employees_range_start','company_employees_range_end','company_turnover_eur'}

def column(n):
    s=''
    while n:
        n,r=divmod(n-1,26);s=chr(65+r)+s
    return s

def text_xml(v):
    s='' if v is None else str(v)
    # Excel interprets literal _xNNNN_ sequences; escape the leading underscore.
    s=re.sub(r'_[xX][0-9A-Fa-f]{4}_',lambda m:'_x005F_'+m.group()[1:],s)
    # Encode XML-forbidden characters instead of emitting malformed XML.
    s=''.join(c if ord(c) in (9,10,13) or 32<=ord(c)<=0xD7FF or 0xE000<=ord(c)<=0xFFFD or 0x10000<=ord(c)<=0x10FFFF else f'_x{ord(c):04X}_' for c in s)
    if len(s.encode('utf-16-le'))//2>MAX_CELL:raise ValueError('Spreadsheet cell exceeds Office limit')
    return escape(s).replace('\r','&#13;')

def cell(ref,v,field='',header=False):
    style=' s="1"' if header else ''
    if field in _NUMERIC and type(v) in (int,float) and math.isfinite(v):
        return f'<c r="{ref}"{style}><v>{v}</v></c>'
    return f'<c r="{ref}" t="inlineStr"{style}><is><t xml:space="preserve">{text_xml(v)}</t></is></c>'

def sheet(headers,rows,*,filter_rows=True):
    end=column(len(headers))+str(len(rows)+1)
    widths=[]
    for i,h in enumerate(headers,1):
        width=48 if h=='field_evidence_refs' else min(42,max(16,len(h)+3))
        widths.append(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>')
    parts=[XML,f'<worksheet xmlns="{NS}"><dimension ref="A1:{end}"/>',
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>',
        '<sheetFormatPr defaultRowHeight="15"/><cols>'+''.join(widths)+'</cols><sheetData>']
    parts.append('<row r="1">'+''.join(cell(column(i)+'1',h,header=True) for i,h in enumerate(headers,1))+'</row>')
    for idx,row in enumerate(rows,2):
        parts.append(f'<row r="{idx}">'+''.join(cell(column(i)+str(idx),v,h) for i,(h,v) in enumerate(zip(headers,row),1))+'</row>')
    parts.append('</sheetData>')
    if filter_rows:parts.append(f'<autoFilter ref="A1:{end}"/>')
    parts.append('</worksheet>')
    return ''.join(parts)

def render_xlsx(rows,metadata,*,research_rows=None):
    if len(rows)>MAX_ROWS:raise ValueError('Spreadsheet exceeds request row limit')
    seen=set();unique=[]
    for row in rows:
        key=(row.get('canonical_company_id'),row.get('canonical_person_id') or '')
        if key[0]:
            if key in seen:continue
            seen.add(key)
        unique.append(row)
    summary=[('Request ID',metadata.get('request_id','')),('Company selection state',metadata.get('state','unknown')),
        ('Research state',metadata.get('research_state','unknown')),('Requested companies',metadata.get('target','')),
        ('Reviewed export rows',len(unique)),('Duplicate canonical pairs omitted',len(rows)-len(unique)),
        ('Generated UTC',metadata.get('generated_at','')),
        ('Interpretation','Current reviewed projection only; blank fields are unknown. Company fallbacks are not verified named contacts.'),
        ('Completeness','A pending, running, failed or empty result is not a successful completed lead discovery.')]
    sheets=[('Leads',sheet(FIELDS,[[r.get(k,'') for k in FIELDS] for r in unique]))]
    if research_rows is not None:
        summary.extend([('Unreviewed research rows',len(research_rows)),
            ('Research guidance','Research sheets contain pending leads only. Confidence describes identity evidence. Predicted emails are unverified. Review before use.')])
    sheets.append(('Request summary',sheet(['Field','Value'],summary,filter_rows=False)))
    if research_rows is not None:
        fields=['company','domain','name','title','requested','match','confidence','profile',
                'phone','published','predicted','mailbox','routing','sources']
        labels=['Company','Domain','Name','Job title','Requested title','Title match','Identity confidence',
                'Profile reference','Published phone','Published email','Predicted email (unverified)',
                'Mailbox check','Domain routing','Sources']
        for section,name in [('main','Pending matches'),('executive_fallback','Executive fallback'),
                             ('operations_fallback','Operations fallback')]:
            group=[r for r in research_rows if r['section']==section]
            if len(group)>300:
                raise ValueError('Research sheet exceeds request limit')
            values=[[chr(10).join(r[k]) if k=='sources' else r[k] for k in fields] for r in group]
            sheets.append((name,sheet(labels,values)))
    numbers=range(1,len(sheets)+1)
    types=XML+'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'+''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in numbers)+'</Types>'
    relns='http://schemas.openxmlformats.org/package/2006/relationships'
    root=XML+f'<Relationships xmlns="{relns}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    tabs=''.join(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>' for i,(name,_) in enumerate(sheets,1))
    workbook=XML+f'<workbook xmlns="{NS}" xmlns:r="{REL}"><bookViews><workbookView/></bookViews><sheets>{tabs}</sheets></workbook>'
    rels=XML+f'<Relationships xmlns="{relns}">'+''.join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in numbers)+f'<Relationship Id="rId{len(sheets)+1}" Type="{REL}/styles" Target="styles.xml"/></Relationships>'
    styles=XML+f'<styleSheet xmlns="{NS}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF176B5C"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for path,body in {'[Content_Types].xml':types,'_rels/.rels':root,'xl/workbook.xml':workbook,'xl/_rels/workbook.xml.rels':rels,'xl/styles.xml':styles,
            **{f'xl/worksheets/sheet{i}.xml':data for i,(_,data) in enumerate(sheets,1)}
        }.items():z.writestr(path,body)
    if buf.tell()>MAX_BYTES:raise ValueError('Spreadsheet exceeds file size limit')
    return buf.getvalue()
