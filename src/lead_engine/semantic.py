"""Optional local-only sentence embeddings. No implicit model downloads or remote inference."""
import hashlib
from pathlib import Path


def model_digest(root):
    root=Path(root).resolve()
    if not root.is_dir():raise ValueError('Model directory unavailable')
    h=hashlib.sha256()
    files=sorted(p for p in root.rglob('*') if p.is_file())
    if not files:raise ValueError('Empty model directory')
    for p in files:
        if p.is_symlink() or not p.resolve().is_relative_to(root):raise ValueError('Model symlink rejected')
        h.update(p.relative_to(root).as_posix().encode()+b'\0')
        with p.open('rb') as f:h.update(hashlib.file_digest(f,'sha256').digest())
    return h.hexdigest()


def load_local_scorer(path,expected_sha256):
    if model_digest(path)!=expected_sha256:raise ValueError('Unapproved model checksum')
    from sentence_transformers import SentenceTransformer
    model=SentenceTransformer(str(Path(path).resolve()),local_files_only=True,trust_remote_code=False,device='cpu')
    def score(query,texts):
        if len(texts)>5000:raise ValueError('Semantic candidate cap')
        q=model.encode([query],normalize_embeddings=True)[0]
        vectors=model.encode(texts,batch_size=32,normalize_embeddings=True,show_progress_bar=False)
        return (vectors@q).tolist()
    return score
