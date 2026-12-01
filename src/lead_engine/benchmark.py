"""Evaluator-only; discovery code does not import answer labels."""
import hashlib,json
from pathlib import Path
from .enrichment import normalize_email

def evaluate(candidates, labels):
    """IDs -> ordered candidates / independently supplied reference email. Never equate match with delivery."""
    top1=top3=denominator=0
    for ident, expected in labels.items():
        expected=normalize_email(expected or '')
        if not expected:continue
        denominator+=1
        options=[normalize_email(x) for x in candidates.get(ident,[])[:3]]
        top1+=bool(options and options[0]==expected)
        top3+=expected in options
    return {'reference_emails':denominator,'top1_matches':top1,'top3_matches':top3,'top1_rate':top1/denominator if denominator else None,'top3_rate':top3/denominator if denominator else None,'mailbox_verification':'not_measured'}

def evaluate_files(candidate_path,label_path):
    raw=Path(candidate_path).read_bytes()
    return {'candidate_sha256':hashlib.sha256(raw).hexdigest(),**evaluate(json.loads(raw),json.loads(Path(label_path).read_bytes()))}
