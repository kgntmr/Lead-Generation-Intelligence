import io,zipfile
from xml.etree import ElementTree as ET
from lead_engine.contact_export import FIELDS
from lead_engine.spreadsheet_export import render_xlsx,NS

def test_workbook_schema_and_literal_cells():
    row={'canonical_company_id':'legal_entity:abc','canonical_person_id':'person:xyz',
        'company_name':'A & B <C>','contact_phone_number':'+35301234567',
        'contact_first_name':'=HYPERLINK("https://example.test","x")','contact_last_name':'_x1234_',
        'company_turnover_eur':5000000,'field_evidence_refs':'{"role":"source"}'}
    payload=render_xlsx([row,row],{'request_id':'lead_request:abc','state':'running'})
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        assert z.testzip() is None
        for n in z.namelist():ET.fromstring(z.read(n))
        s=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        ns={'s':NS}
        rows=s.findall('s:sheetData/s:row',ns)
        assert len(rows)==2
        def values(r):return [c.findtext('s:is/s:t',default=c.findtext('s:v',default='',namespaces=ns),namespaces=ns) for c in r]
        assert values(rows[0])==list(FIELDS)
        data=dict(zip(FIELDS,values(rows[1])))
        assert data['contact_phone_number']=='+35301234567'
        assert data['company_name']=='A & B <C>'
        assert data['contact_first_name']==row['contact_first_name']
        assert data['contact_last_name']=='_x005F_x1234_'
        assert data['company_turnover_eur']=='5000000'
        assert not s.findall('.//s:f',ns)
        assert s.find('s:autoFilter',ns).attrib['ref'].endswith('2')
        assert s.find('s:sheetViews/s:sheetView/s:pane',ns).attrib['state']=='frozen'
        summary=z.read('xl/worksheets/sheet2.xml').decode()
        assert 'running' in summary and 'Company fallbacks' in summary

def test_empty_workbook_has_headers_and_status():
    with zipfile.ZipFile(io.BytesIO(render_xlsx([],{'state':'completed'}))) as z:
        s=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        assert len(s.findall('s:sheetData/s:row',{'s':NS}))==1
