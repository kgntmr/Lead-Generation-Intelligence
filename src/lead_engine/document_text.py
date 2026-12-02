"""Resource-bounded text PDF extraction subprocess; no OCR or embedded actions."""
import io,json,sys
def main():
    import resource
    resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU,(6,6))
    from pypdf import PdfReader
    raw=sys.stdin.buffer.read(10_000_001)
    if len(raw)>10_000_000 or not raw.startswith(b'%PDF-'):raise ValueError('PDF limit')
    reader=PdfReader(io.BytesIO(raw),strict=True)
    if reader.is_encrypted or len(reader.pages)>40:raise ValueError('PDF page limit')
    result=[];size=0
    for i,page in enumerate(reader.pages):
        content=page.extract_text() or ''
        size+=len(content)
        if size>200000:raise ValueError('PDF text limit')
        result.append([f'page {i+1}',content])
    sys.stdout.write(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':main()
