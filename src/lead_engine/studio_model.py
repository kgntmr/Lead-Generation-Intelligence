"""Portable, bounded OpenAI-compatible company research reasoning.

No tools, contact data, raw documents, live web access or arbitrary client URLs.
"""
import json
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

SECTORS = ('manufacturing', 'wholesale', 'distribution')
OBJECTIVES = ('qualification', 'evidence_gaps')
MAX_COMPANIES = 10

class Job(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,40}$')
    mode: Literal['research','benchmark','web'] = 'research'
    objective: Literal['qualification','evidence_gaps'] = 'qualification'
    sector: Literal['manufacturing','wholesale','distribution'] = 'manufacturing'
    limit: int = Field(default=5, ge=1, le=MAX_COMPANIES)
    request_key: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,80}$')

class Decision(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    candidate: str
    fit: Literal['confirmed','provisional','outside']
    next_action: Literal['staff_evidence','revenue_evidence','refresh_evidence','review','defer']

class Output(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    decisions: list[Decision] = Field(max_length=MAX_COMPANIES)

@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    base_url: str
    model: str
    api_key: str

def providers(*, local=False):
    """Only operator-configured destinations; missing secrets disable a provider."""
    raw = json.loads(os.getenv('KW_STUDIO_PROVIDERS','[]'))
    if not isinstance(raw,list) or len(raw)>10: raise ValueError('Invalid provider configuration')
    result = {}
    for p in raw:
        if set(p)!={'id','label','base_url','model','key_env'}: raise ValueError('Invalid provider configuration')
        if any(not isinstance(v,str) or len(v)>240 for v in p.values()): raise ValueError('Invalid provider configuration')
        u=urlsplit(p['base_url'])
        if (u.username or u.password or u.query or u.fragment or not u.hostname or
            not (u.scheme=='https' or (local and u.scheme=='http' and u.hostname in ('localhost','127.0.0.1','host.docker.internal','ollama'))) or
            not re.fullmatch(r'[A-Za-z0-9_-]{1,40}',p['id']) or p['id'] in result or
            not p['model'] or not p['label'] or
            not re.fullmatch(r'KW_STUDIO_KEY_[A-Z0-9_]+',p['key_env'])):
            raise ValueError('Invalid provider configuration')
        key=os.getenv(p['key_env'])
        if key or (local and u.scheme=='http'):
            result[p['id']]=Provider(p['id'],p['label'],p['base_url'].rstrip('/'),p['model'],key or '')
    return result

def expected(row):
    lo,hi,revlo,revhi=(row[k] for k in ('employees_low','employees_high','revenue_low','revenue_high'))
    if (hi is not None and hi<20) or (lo is not None and lo>100) or (revhi is not None and revhi<5_000_000):return 'outside'
    if lo is not None and hi is not None and 20<=lo<=hi<=100 and revlo is not None and revlo>=5_000_000:return 'confirmed'
    return 'provisional'

def benchmark():
    return [{'candidate':f'C{i+1}','employees_low':lo,'employees_high':hi,'revenue_low':rl,'revenue_high':rh}
            for i,(lo,hi,rl,rh) in enumerate([(30,50,6_000_000,8_000_000),(None,None,6_000_000,None),(5,12,8_000_000,None),(40,60,None,None),(150,200,7_000_000,None),(22,80,2_000_000,3_000_000)])]

def evaluate(provider, rows, objective, *, transport=None):
    """Send only opaque candidate IDs and numeric company ranges."""
    fields=('candidate','employees_low','employees_high','revenue_low','revenue_high')
    data=[{k:r[k] for k in fields} for r in rows]
    if not data or len(data)>MAX_COMPANIES:raise ValueError('No bounded candidates')
    prompt=('Classify each provided candidate against 20–100 employees and EUR 5m+ revenue. '
            'Confirmed requires both employee bounds inside range and lower revenue >= 5000000; outside requires '
            'upper employee bound <20, lower employee bound >100, or upper revenue <5000000; otherwise provisional. '
            'Null is unknown. Return only JSON {"decisions":[{"candidate":"C1","fit":"provisional","next_action":"staff_evidence"}]}. '
            'next_action must be staff_evidence, revenue_evidence, refresh_evidence, review or defer. '
            'Use each supplied ID exactly once, no other fields. This is a draft company research assessment, not contact research.')
    body={'model':provider.model,'messages':[{'role':'system','content':prompt},{'role':'user','content':json.dumps({'objective':objective,'candidates':data})}],'max_tokens':1200,'stream':False}
    headers={'Authorization':'Bearer '+provider.api_key} if provider.api_key else {}
    start=time.monotonic()
    with httpx.Client(timeout=httpx.Timeout(30,connect=5),follow_redirects=False,trust_env=False,transport=transport) as client:
        with client.stream('POST',provider.base_url+'/chat/completions',json=body,headers=headers) as response:
            response.raise_for_status()
            raw=bytearray()
            for chunk in response.iter_bytes():
                raw.extend(chunk)
                if len(raw)>65536 or time.monotonic()-start>45:raise ValueError('Model response exceeds limits')
    result=json.loads(raw)
    output=Output.model_validate_json(result['choices'][0]['message']['content'])
    if sorted(x.candidate for x in output.decisions)!=sorted(r['candidate'] for r in rows):raise ValueError('Model candidate mismatch')
    by_id={r['candidate']:r for r in rows}
    return {'decisions':[d.model_dump()|{'rule_fit':expected(by_id[d.candidate])} for d in output.decisions],
            'agreement':sum(d.fit==expected(by_id[d.candidate]) for d in output.decisions),'total':len(rows),
            'elapsed_ms':round((time.monotonic()-start)*1000)}

def main():
    """Local Docker/CLI benchmark, no graph or external contact data."""
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('provider')
    args=parser.parse_args()
    provider=providers(local=True).get(args.provider)
    if provider is None:parser.error('Provider not configured')
    try: print(json.dumps(evaluate(provider,benchmark(),'qualification'),indent=2))
    except (ValueError,KeyError,IndexError,TypeError,httpx.HTTPError):
        parser.exit(1,'Model unavailable or incompatible\n')

if __name__=='__main__':main()
