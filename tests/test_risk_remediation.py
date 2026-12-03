"""Regression tests for local document containment and reviewed watch evidence."""
import io
import json
import os
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import update

from lead_engine.document_sandbox import parser_environment, parse_document
from lead_engine.store import claims


def test_parser_environment_no_inherited_secrets(tmp_path, monkeypatch):
    for name in ('KW_DATABASE_URL','KW_RESEARCH_WAKE_SECRET','HTTPS_PROXY','LD_PRELOAD','PYTHONPATH','TESSDATA_PREFIX'):
        monkeypatch.setenv(name,'synthetic-secret')
    env=parser_environment(tmp_path,ocr=True)
    assert env['KW_PDF_OCR_ENABLED']=='1'
    assert env['HOME']==str(tmp_path)
    assert 'synthetic-secret' not in env.values()
    assert not set(env)&{'KW_DATABASE_URL','KW_RESEARCH_WAKE_SECRET','HTTPS_PROXY','LD_PRELOAD','PYTHONPATH','TESSDATA_PREFIX'}


@pytest.mark.skipif(sys.platform!='linux',reason='Linux release containment')
def test_native_socket_creation_denied():
    command=(
        'from lead_engine.document_sandbox import isolate_network; '
        'import socket,errno; isolate_network(); '
        'exec("try:\\n socket.socket()\\nexcept PermissionError as e:\\n assert e.errno==errno.EPERM\\nelse:\\n raise AssertionError(\\\'socket allowed\\\')")'
    )
    subprocess.run([sys.executable,'-I','-c',command],check=True,timeout=10)


@pytest.mark.skipif(sys.platform!='linux',reason='Linux release containment')
def test_office_actual_child_and_hostile_xml():
    from lead_engine.public_document import W
    def doc(xml):
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as archive:
            archive.writestr('[Content_Types].xml','<Types/>')
            archive.writestr('word/document.xml',xml)
        return stream.getvalue()
    valid=f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>Synthetic role</w:t></w:r></w:p></w:body></w:document>'
    assert parse_document(doc(valid),'office_xml')==[['DOCX body','Synthetic role']]
    with pytest.raises(ValueError):
        parse_document(doc('<!DOCTYPE x [<!ENTITY x SYSTEM "file:///etc/passwd">]>'+valid),'office_xml')


def test_watch_digest_requires_explicit_reviewed_departure(prod_store,seeded):
    from lead_engine.watchlists import reviewed_events
    from lead_engine.store import now
    watch={'id':'synthetic-watch','state':'enabled',
        'scope_json':json.dumps({'account_ids':[seeded['a']],'person_id':seeded['p']}),
        'created_at':datetime.now(timezone.utc)-timedelta(days=1)}
    with prod_store.engine.begin() as c:
        role=prod_store.claim(c,seeded['p'],'works_at',{'title':'CFO'},seeded['snap'],'reviewed role',object_id=seeded['a'],status='accepted')
    assert reviewed_events(prod_store,watch)['events']==[]
    with prod_store.engine.begin() as c:
        c.execute(update(claims).where(claims.c.id==role).values(status='retracted',valid_to=now()))
    assert reviewed_events(prod_store,watch)['events']==[]
    with prod_store.engine.begin() as c:
        dep=prod_store.claim(c,seeded['p'],'professional_departure',{'explicit_departure':True},seeded['snap'],'departure',object_id=seeded['a'],status='accepted')
        c.execute(update(claims).where(claims.c.id==role).values(valid_to=now()))
    digest=reviewed_events(prod_store,watch)
    assert len(digest['events'])==1 and digest['events'][0]['evidence_ids']==[role,dep]
    assert reviewed_events(prod_store,watch)==digest
    with prod_store.engine.begin() as c:prod_store.suppress(c,seeded['p'],'synthetic')
    assert reviewed_events(prod_store,watch)['events']==[]


def test_explicit_role_replacement_requires_review_and_drives_digest(prod_store,seeded):
    from lead_engine.contact_review import replace_role
    from lead_engine.watchlists import reviewed_events
    from sqlalchemy import select
    watch={'id':'synthetic-change-watch','state':'enabled',
        'scope_json':json.dumps({'account_ids':[seeded['a']],'person_id':seeded['p']}),
        'created_at':datetime.now(timezone.utc)-timedelta(days=1)}
    with prod_store.engine.begin() as c:
        old=prod_store.claim(c,seeded['p'],'works_at',{'title':'Finance Director'},seeded['snap'],'old role',object_id=seeded['a'],status='accepted')
        new=prod_store.claim(c,seeded['p'],'works_at',{'title':'CFO'},seeded['snap'],'new role',object_id=seeded['a'],status='accepted')
    assert reviewed_events(prod_store,watch)['events']==[]
    event=replace_role(prod_store,old,new,'synthetic-reviewer')
    digest=reviewed_events(prod_store,watch)
    assert len(digest['events'])==1 and digest['events'][0]['kind']=='reviewed_role_change'
    assert digest['events'][0]['evidence_ids']==[old,new,event]
    with prod_store.engine.connect() as c:
        assert c.execute(select(claims.c.status).where(claims.c.id==old)).scalar_one()=='retracted'
        assert c.execute(select(claims.c.status).where(claims.c.id==new)).scalar_one()=='accepted'
    with pytest.raises(PermissionError):replace_role(prod_store,old,new,'synthetic-reviewer')
    with prod_store.engine.begin() as c:prod_store.suppress(c,seeded['p'],'synthetic')
    assert reviewed_events(prod_store,watch)['events']==[]
