"""Resource-bounded PDF extraction; OCR only for otherwise unreadable pages.

OCR is opt-in and uses local binaries; no document leaves the worker.
Recognized text is an observation requiring the same review as parsed text.
"""
import io,json,sys,os,shutil,subprocess,tempfile
from .document_sandbox import parser_environment,isolate_network
from pathlib import Path

def ocr_pages(raw,indices):
    if not indices:return {}
    if os.environ.get('KW_PDF_OCR_ENABLED')!='1':return {}
    render=shutil.which('pdftoppm');ocr=shutil.which('tesseract')
    if not render or not ocr:raise RuntimeError('OCR binaries unavailable')
    out={}
    with tempfile.TemporaryDirectory(prefix='kw-ocr-') as tmp:
        path=Path(tmp)/'input.pdf';path.write_bytes(raw)
        for i in indices[:2]:
            prefix=Path(tmp)/'page'
            image=prefix.with_suffix('.png')
            subprocess.run([render,'-f',str(i+1),'-l',str(i+1),'-r','120','-scale-to','1800','-png','-singlefile',str(path),str(prefix)],check=True,timeout=4,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=parser_environment(tmp),cwd=tmp,close_fds=True)
            if not image.is_file() or image.stat().st_size>8_000_000:raise ValueError('OCR image limit')
            res=subprocess.run([ocr,str(image),'stdout','-l','eng','--psm','6'],check=True,timeout=5,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=parser_environment(tmp),cwd=tmp,close_fds=True)
            if len(res.stdout)>100000:raise ValueError('OCR output limit')
            out[i]=res.stdout.decode('utf-8',errors='replace')
            image.unlink()
    return out

def extract(raw):
    from pypdf import PdfReader
    if len(raw)>10_000_000 or not raw.startswith(b'%PDF-'):raise ValueError('PDF limit')
    reader=PdfReader(io.BytesIO(raw),strict=True)
    if reader.is_encrypted or len(reader.pages)>40:raise ValueError('PDF page limit')
    texts=[];size=0
    for page in reader.pages:
        content=page.extract_text() or ''
        size+=len(content)
        if size>200000:raise ValueError('PDF text limit')
        texts.append(content)
    unreadable=[i for i,content in enumerate(texts) if not content.strip()]
    recovered=ocr_pages(raw,unreadable)
    result=[]
    for i,content in enumerate(texts):
        if i in recovered:result.append([f'page {i+1} (OCR; review required)',recovered[i]])
        else:result.append([f'page {i+1}',content])
    if sum(len(x[1]) for x in result)>200000:raise ValueError('PDF text limit')
    return result

def main():
    import resource
    resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU,(6,6))
    resource.setrlimit(resource.RLIMIT_FSIZE,(16*1024*1024,16*1024*1024))
    isolate_network()
    raw=sys.stdin.buffer.read(10_000_001)
    kind=sys.argv[1] if len(sys.argv)==2 else 'pdf'
    if kind=='pdf':result=extract(raw)
    elif kind=='office_xml':
        from .public_document import office_blocks
        result=office_blocks(raw)
    else:raise ValueError('Unknown document type')
    sys.stdout.write(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':main()
