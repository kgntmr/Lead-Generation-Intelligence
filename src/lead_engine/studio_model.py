"""Portable, bounded OpenAI-compatible company research reasoning.

No tools, contact data, raw documents, live web access or arbitrary client URLs.
"""
import json
import os
import re
import time
import math
from . import studio_discipline as discipline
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
    mode: Literal['research','benchmark','web','adaptive_web'] = 'research'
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
    context_length: int = 8192
    max_output_tokens: int = 1200
    capabilities: tuple = ('chat','json')
    input_price: float | None = None  # USD per million tokens, operator declared
    output_price: float | None = None
    max_cost: float | None = None  # USD per call, operator declared
    agent: dict | None = None  # research-agent settings; ignored by the Studio planner

AGENT_KEYS={'max_output_tokens','context_length','timeout_s','thinking','reasoning_effort','cached_input_price',
            'json_mode','temperature'}

def agent_settings(value):
    """Optional research-agent limits. The Studio 1200-token planner limit is unchanged."""
    if value is None:return None
    if not isinstance(value,dict) or set(value)-AGENT_KEYS:raise ValueError('Invalid agent configuration')
    d={'max_output_tokens':4096,'context_length':32768,'timeout_s':90,'thinking':'omit','reasoning_effort':None,
       'cached_input_price':None,'json_mode':True,'temperature':None,**value}
    num=lambda v,lo,hi:type(v) in (int,float) and not isinstance(v,bool) and math.isfinite(v) and lo<=v<=hi
    if (type(d['max_output_tokens']) is not int or not 256<=d['max_output_tokens']<=8192 or
        type(d['context_length']) is not int or not 4096<=d['context_length']<=131072 or
        not num(d['timeout_s'],5,120) or d['thinking'] not in ('omit','disabled','enabled') or
        d['reasoning_effort'] not in (None,'low','medium','high','max') or
        (d['cached_input_price'] is not None and not num(d['cached_input_price'],0,10000)) or
        type(d['json_mode']) is not bool or (d['temperature'] is not None and not num(d['temperature'],0,2))):
        raise ValueError('Invalid agent configuration')
    return d

def providers(*, local=False):
    """Only operator-configured destinations; missing secrets disable a provider."""
    raw = json.loads(os.getenv('KW_STUDIO_PROVIDERS','[]'))
    if not isinstance(raw,list) or len(raw)>10: raise ValueError('Invalid provider configuration')
    result = {}
    for p in raw:
        required={'id','label','base_url','model','key_env'}
        optional={'context_length','max_output_tokens','capabilities','input_price','output_price','max_cost','agent'}
        if not isinstance(p,dict) or not required<=set(p) or set(p)-required-optional: raise ValueError('Invalid provider configuration')
        if any(not isinstance(p[k],str) or len(p[k])>240 for k in required): raise ValueError('Invalid provider configuration')
        ctx=p.get('context_length',8192); out=p.get('max_output_tokens',1200)
        caps=p.get('capabilities',['chat','json'])
        prices=[p.get(k) for k in ('input_price','output_price','max_cost')]
        if (type(ctx) is not int or not 2048<=ctx<=2_000_000 or type(out) is not int or not 128<=out<=1200 or
            not isinstance(caps,list) or any(not isinstance(v,str) for v in caps) or set(caps)!={'chat','json'} or len(caps)!=2 or
            any(v is not None and (type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=10000) for v in prices) or
            (any(v is not None for v in prices) and not all(v is not None for v in prices))):
            raise ValueError('Invalid capability or cost configuration')
        u=urlsplit(p['base_url'])
        if (u.username or u.password or u.query or u.fragment or not u.hostname or
            not (u.scheme=='https' or (local and u.scheme=='http' and u.hostname in ('localhost','127.0.0.1','host.docker.internal','ollama'))) or
            not re.fullmatch(r'[A-Za-z0-9_-]{1,40}',p['id']) or p['id'] in result or p['id'] in ('auto','public_web') or
            not p['model'] or not p['label'] or
            not re.fullmatch(r'KW_STUDIO_KEY_[A-Z0-9_]+',p['key_env'])):
            raise ValueError('Invalid provider configuration')
        key=os.getenv(p['key_env'])
        if key or (local and u.scheme=='http'):
            result[p['id']]=Provider(p['id'],p['label'],p['base_url'].rstrip('/'),p['model'],key or '',ctx,out,tuple(sorted(caps)),*prices,
                                     agent_settings(p.get('agent')))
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
    if any(not re.fullmatch(r'C[1-9][0-9]?',r['candidate']) or
           any(v is not None and (type(v) is not int or not 0<=v<=10**12) for k,v in r.items() if k!='candidate')
           for r in data) or len({r['candidate'] for r in data})!=len(data):
        raise ValueError('Invalid bounded candidate data')
    prompt=discipline.PROMPT
    body={'model':provider.model,'messages':[{'role':'system','content':prompt},{'role':'user','content':json.dumps({'objective':objective,'candidates':data})}],'max_tokens':provider.max_output_tokens,'stream':False}
    # Conservative byte bound plus fixed framing allowance. Actual pricing and
    # tokenization remain provider-dependent; do not claim a billing guarantee.
    input_bound=len(json.dumps(body,ensure_ascii=True).encode())+512
    if input_bound+provider.max_output_tokens>provider.context_length:raise ValueError('Context limit')
    if provider.max_cost is not None:
        ceiling=(input_bound*provider.input_price+provider.max_output_tokens*provider.output_price)/1_000_000
        if ceiling>provider.max_cost:raise ValueError('Configured cost limit')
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
    usage=result.get('usage') or {}
    if not isinstance(usage,dict):usage={}
    it,ot=usage.get('prompt_tokens'),usage.get('completion_tokens')
    measured=all(type(v) is int and 0<=v<=2_000_000 for v in (it,ot))
    cost=(it*provider.input_price+ot*provider.output_price)/1_000_000 if measured and provider.input_price is not None else None
    return {'discipline':discipline.VERSION,'suite':discipline.SUITE,'fingerprint':discipline.fingerprint(provider),
            'action_agreement':sum(d.next_action==discipline.next_action(by_id[d.candidate],expected(by_id[d.candidate])) for d in output.decisions),
            'usage':{'prompt_tokens':it,'completion_tokens':ot} if measured else None,
            'estimated_cost':cost,'contract_valid':True,'unsupported_fields':0,
            'unmeasured':['independent_market_accuracy','contact_attribution','relationship_accuracy','live_discovery_yield'],
            'decisions':[d.model_dump()|{'rule_fit':expected(by_id[d.candidate])} for d in output.decisions],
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
