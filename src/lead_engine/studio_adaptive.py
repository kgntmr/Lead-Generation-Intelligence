"""Bounded model-directed company research; no raw sources or identities sent."""
from dataclasses import dataclass,field
import json,time,os
from urllib.parse import urlsplit
import httpx
from . import studio_model as model

VERSION='adaptive-company-v2'
MAX_CALLS=3
PROMPT=('Choose one approved next company research action using the supplied typed evidence and gaps. '
        'Prefer resolving missing or conflicting headcount and turnover, then ERP evidence. '
        'Prefer a promising dated corporate PDF when appropriate; do not assume any source contains a fact. '
        'Avoid repeated low-yield source types. Choose 0 to stop or a listed action number. '
        'Return only JSON {"choice":1}. Never provide URLs or other fields.')

def enabled():return os.getenv('KW_STUDIO_ADAPTIVE_ENABLED')=='1'

def eligible_provider(p):
    return p is not None and p.max_cost is not None and p.input_price is not None and p.output_price is not None

def kind(url):
    from . import studio_web as web
    path=urlsplit(url).path
    if web.PDF_PATH.fullmatch(path):return 'pdf'
    if any(v in path.casefold() for v in ('annual-report','financial-results','facts-and-figures')):return 'financial_page'
    if 'sustainability' in path.casefold():return 'sustainability_page'
    return 'company_page'

def evidence_summary(row,result,queue,history):
    # No names, IDs, URLs, text, person identifiers, source content or
    # commercially sensitive notes are transmitted. Only numeric ranges and
    # fixed enumerations. Do not rely on model comments as facts.
    existing={k:row.get('existing',{}).get(k,[None,None]) for k in ('employees','revenue_eur')}
    facts=[]
    for f in result['facts']:
        if f['field'] in ('employees','revenue_eur') and not f.get('historical_context'):
            facts.append({'field':f['field'],'low':f['low'],'high':f['high']})
    counts={k:{'attempted':0,'evidence_found':0} for k in ('pdf','company_page','financial_page','sustainability_page')}
    for run in history[:30]:
        for company in run.get('companies',[])[:3]:
            for source in company.get('sources',[])[:3]:
                k=kind(source.get('source','')) if isinstance(source.get('source'),str) else 'company_page'
                counts[k]['attempted']+=1
                counts[k]['evidence_found']+=int(source.get('state')=='evidence_found')
    return {'existing':existing,'observations':facts,'erp_observed':any(f['field']=='erp_product' for f in result['facts']),
            'prior_source_yields':counts,'current_attempts':[{'kind':kind(s['source']),
            'evidence_found':s['state']=='evidence_found'} for s in result['sources']],
            'actions':[{'choice':i+1,'kind':kind(url)} for i,url in enumerate(queue)]}

@dataclass
class Planner:
    provider: model.Provider
    history: list
    transport: object=None
    attempts: list=field(default_factory=list)
    reserved: float=0.0

    def choose(self,row,result,queue,deadline,guard):
        if not queue:return 0
        data=evidence_summary(row,result,queue,self.history)
        return self._request(data,PROMPT,deadline,guard,lambda d: self._choice(d,queue),0)

    @staticmethod
    def _choice(decision,queue):
        if not isinstance(decision,dict) or set(decision)!={'choice'} or type(decision['choice']) is not int or not 0<=decision['choice']<=len(queue):raise ValueError('Invalid action')
        return decision['choice']

    def investigate(self,row,result,queue,passages,search_allowed,deadline,guard):
        from .studio_investigation import prompt_data, validate_decision, RESEARCH_PROMPT
        data=prompt_data(row,result,queue,passages,self.history,search_allowed)
        return self._request(data,RESEARCH_PROMPT,deadline,guard,lambda d:validate_decision(d,queue,passages,search_allowed,row),None)

    def _request(self,data,prompt,deadline,guard,validate,fallback):
        if not enabled() or not guard():return fallback
        if len(self.attempts)>=MAX_CALLS or time.monotonic()>=deadline-2:return fallback
        p=self.provider
        if not eligible_provider(p):return fallback
        body={'model':p.model,'messages':[{'role':'system','content':prompt},{'role':'user','content':json.dumps(data)}],
              'max_tokens':p.max_output_tokens,'stream':False}
        bound=len(json.dumps(body,ensure_ascii=True).encode())+512
        reserve=(bound*p.input_price+body['max_tokens']*p.output_price)/1_000_000
        if bound+body['max_tokens']>p.context_length or self.reserved+reserve>p.max_cost:return fallback
        self.reserved+=reserve
        receipt={'state':'invalid_or_unavailable','choice':0,'reserved_cost':reserve,'usage':None,'estimated_cost':None}
        self.attempts.append(receipt)
        start=time.monotonic()
        try:
            if not enabled() or not guard():return fallback
            remaining=min(12,deadline-start)
            if remaining<=1:return fallback
            headers={'Authorization':'Bearer '+p.api_key} if p.api_key else {}
            with httpx.Client(timeout=httpx.Timeout(remaining,connect=min(3,remaining)),follow_redirects=False,trust_env=False,transport=self.transport) as c:
                with c.stream('POST',p.base_url+'/chat/completions',headers=headers,json=body) as r:
                    r.raise_for_status()
                    raw=bytearray()
                    for chunk in r.iter_bytes():
                        raw.extend(chunk)
                        if len(raw)>8192 or time.monotonic()>=deadline:raise ValueError('Response limit')
            v=json.loads(raw);decision=json.loads(v['choices'][0]['message']['content'])
            usage=v.get('usage') or {}
            it,ot=usage.get('prompt_tokens'),usage.get('completion_tokens')
            if all(type(t) is int and 0<=t<=2_000_000 for t in (it,ot)):
                receipt['usage']={'prompt_tokens':it,'completion_tokens':ot}
                receipt['estimated_cost']=(it*p.input_price+ot*p.output_price)/1_000_000
                # A provider exceeding the declared token contract cannot
                # cause another call in this run.
                if it>bound or ot>body['max_tokens']:
                    self.reserved=p.max_cost
                    raise ValueError('Provider exceeded declared token bounds')
            decision=validate(decision)
            if not enabled() or not guard() or time.monotonic()>=deadline:return fallback
            choice=decision if type(decision) is int else decision.get('choice',0)
            action=('open' if choice else 'stop') if type(decision) is int else decision['action']
            receipt.update(state='stopped' if action=='stop' else 'selected',choice=choice,action=action)
            return decision
        except (ValueError,TypeError,KeyError,IndexError,AttributeError,httpx.HTTPError):
            return fallback
        finally:receipt['elapsed_ms']=round((time.monotonic()-start)*1000)

    def report(self):
        return {'discipline':VERSION,'model':self.provider.model,'attempts':self.attempts,
                'reserved_cost':self.reserved,'max_cost':self.provider.max_cost,
                'estimated_cost':sum(x['estimated_cost'] for x in self.attempts) if all(x['estimated_cost'] is not None for x in self.attempts) else None}
