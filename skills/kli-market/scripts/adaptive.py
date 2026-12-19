"""Offline next-action planner and aggregate error analysis. No network or contacts."""
import json,sys,re
from collections import Counter
from sources import host

# Each action changes source family or question; never counts as completed merely by planning.
METHODS={
 'baseline':('initial','Identify employer/name; search named mobile, published work email, domain and role'),
 'identity_disambiguation':('identity','Resolve abbreviated/compound surnames, credential suffixes, namesakes and employer via dated employer bios and professional profiles'),
 'identity_trade':('identity','Seek named appointment/finance interviews, industry association, event and trade publication'),
 'domain_legal_brand':('domain','Reconcile legal name, trading brand, parent, country and official website; find explicitly published corporate email domains'),
 'domain_supplier':('domain','Check supplier/dealer directories, trade PDFs and dated official company disclosures for actual mail hosts'),
 'mobile_trade':('mobile','Check named business mobiles in industry directories, event programmes and exhibitor catalogues'),
 'mobile_partner':('mobile','Check supplier, partner, distributor and ERP case-study named business contacts'),
 'mobile_archive':('mobile','Inspect permitted dated archived employer/team contacts; keep old numbers historical'),
 'email_employer':('published','Read original employer team/profile/contact blocks, public structured contact markup and mailto attribution'),
 'email_pdf':('published','Search exact person and employer in trade guides, awards, brochures, product specifications and public business PDFs'),
 'pattern_named_pairs':('pattern','Search exact employer mail host in documents; independently review named employee examples and format exceptions'),
 'pattern_public_formats':('pattern','Look up public employer-and-domain aggregate format descriptions as weak hints; verify original descriptions'),
 'email_archive':('published','Search dated archived team pages and older public trade documents; distinguish historical from current'),
 'pattern_disagreement':('pattern','Seek a genuinely independent source for competing formats; rank evidence-supported alternatives'),
 'office_direct':('office','Search named direct dial/DDI and extension; compare company switchboard and staff numbers'),
 'office_trade':('office','Check named office/extension at business events, partners and association directories'),
 'profile_confirmation':('profile','Reconcile exact individual profile and current employer/role with independently dated sources')
}
OUTCOMES={'found','no_result','blocked','limited','conflicting','historical_only','not_applicable'}
GAINS={'published_email','named_mobile','direct_office','current_role','profile_confirmed','domain_confirmed','strong_candidate','weak_candidate'}

def method_summary(targets):
    """Count distinct target/method evidence gains; no contact values leave this summary."""
    tried={};found={};quality={};block={}
    for t in targets:
        if t.get('suppressed') or t.get('excluded'):continue
        for a in t.get('attempts',[]):
            m=a.get('method');o=a.get('outcome')
            if m not in METHODS or o not in OUTCOMES or o=='not_applicable':continue
            i=t['id'];tried.setdefault(m,set()).add(i)
            if o in ('blocked','limited'):block.setdefault(m,set()).add(i)
            if o!='found' or a.get('source_reviewed') is not True:continue
            gains=set(a.get('gains',[]))&GAINS
            if gains:found.setdefault(m,set()).add(i)
            for g in gains:quality.setdefault(m,{}).setdefault(g,set()).add(i)
    return {m:dict(attempted=len(ids),gains=len(found.get(m,set())),blocked_or_limited=len(block.get(m,set())),
                   by_gain={g:len(v) for g,v in quality.get(m,{}).items()}) for m,ids in sorted(tried.items())}

def method_bonus(method,stats):
    """Small bounded preference based on repeated observed gains, not target answers."""
    d=stats.get(method,{})
    n,g=d.get('attempted',0),d.get('gains',0)
    if type(n) is not int or type(g) is not int or n<3 or not 0<=g<=n:return 0
    return min(5,round(5*g/n))


def quoted(s):
    if not isinstance(s,str) or not s.strip() or any(c in s for c in '"\r\n'):raise ValueError('invalid search label')
    return '"'+s.strip()+'"'

def searches(t,method):
    p,c=quoted(t['person']),quoted(t['company'])
    try:d=host(t.get('domain',''))
    except (ValueError,TypeError):d=''
    dm=f'"@{d}"' if d else c
    # Search plans use only known business identities and domains, never guessed addresses.
    identity=f'{p} {c}'
    q={
      'baseline':[f'{identity} ("mobile" OR "mob" OR "+353 8" OR "087" OR "086")',f'{identity} (email OR contact OR finance OR director)',f'{c} ("contact us" OR "about us" OR "website")'],
      'identity_disambiguation':[f'{identity} ("finance" OR "director" OR "manager" OR "profile")',f'{c} ("appointed" OR "management team" OR "financial controller")'],
      'identity_trade':[f'{identity} ("conference" OR "interview" OR "appointed" OR "association")',f'{identity} filetype:pdf'],
      'domain_legal_brand':[f'{c} ("trading as" OR "parent company" OR "subsidiary" OR "contact")',f'{c} Ireland ("email" OR "website" OR "legal name")'],
      'domain_supplier':[f'{c} ("distributor" OR "supplier" OR "exhibitor" OR "catalogue") email',f'{c} filetype:pdf ("email" OR "contact")'],
      'mobile_trade':[f'{identity} ("mobile" OR "mob" OR "+353" OR "087" OR "086") (filetype:pdf OR "directory" OR "exhibitor")',f'{identity} ("delegate" OR "speaker" OR "finalist") ("contact" OR "mobile")'],
      'mobile_partner':[f'{identity} ("supplier" OR "distributor" OR "case study" OR "partner") ("phone" OR "mobile")'],
      'mobile_archive':[f'{identity} ("mobile" OR "telephone") ("archive" OR "previous" OR filetype:pdf)'],
      'email_employer':[f'{identity} {dm} (email OR contact)',f'{identity} ("team" OR "management" OR "mailto")'],
      'email_pdf':[f'{identity} (filetype:pdf OR "catalogue" OR "trade mission" OR "finalist")',f'{identity} ("supplier" OR "exhibitor" OR "industry directory") email'],
      'pattern_named_pairs':[f'{dm} (filetype:pdf OR "exhibitor" OR "contact" OR "team")',f'{c} {dm} ("manager" OR "director" OR "sales" OR "finance")'],
      'pattern_public_formats':[f'{c} {quoted(d) if d else "email"} ("email format" OR "email pattern" OR "email convention")'],
      'email_archive':[f'{identity} ("archive" OR "historical" OR "contact") {dm}'],
      'pattern_disagreement':[f'{dm} ("business development" OR "commercial" OR "finance") (filetype:pdf OR "directory" OR "contact")',f'{c} {dm} ("email format" OR "email convention")'],
      'office_direct':[f'{identity} ("direct dial" OR "direct line" OR "extension" OR "DDI")'],
      'office_trade':[f'{identity} ("office" OR "telephone" OR "extension") ("association" OR "supplier" OR filetype:pdf)'],
      'profile_confirmation':[f'{identity} ("profile" OR "management team" OR "appointment")',f'{identity} site:linkedin.com/in']
    }
    return q[method]

def next_round(targets,budget=10,method_stats=None):
    if not isinstance(budget,int) or budget<0:raise ValueError('budget')
    queue=[];deferred=[];seen=set()
    for t in targets:
        i=t['id']
        if i in seen:raise ValueError('duplicate target id')
        seen.add(i)
        if t.get('suppressed') or t.get('excluded') or t.get('identity')=='former':
            deferred.append(dict(id=i,reason='suppressed, excluded or former target'));continue
        tried={a['method'] for a in t.get('attempts',[]) if a.get('outcome') in OUTCOMES}
        if 'baseline' not in tried:
            choices=[(1000,'baseline')]
        else:
            choices=[]
            # Reallocate effort to genuinely unresolved, high-value dependencies.
            identity=t.get('identity','unresolved')
            domain=t.get('domain_status','unresolved');email=t.get('email','none')
            mobile=t.get('mobile','none');office=t.get('office','none')
            if identity!='current':
                choices += [(90,'identity_disambiguation'),(81,'identity_trade')]
            if domain!='confirmed' and email!='published':
                choices += [(85,'domain_legal_brand'),(77,'domain_supplier')]
            if mobile!='published':
                choices += [(83,'mobile_trade'),(60,'mobile_partner'),(36,'mobile_archive')]
            if email!='published':
                if email=='none':
                    choices += [(88,'email_employer'),(82,'email_pdf'),(80,'pattern_named_pairs'),(68,'pattern_public_formats'),(49,'email_archive'),(56,'pattern_disagreement')]
                elif email=='weak':
                    choices += [(80,'pattern_named_pairs'),(78,'pattern_disagreement'),(75,'email_pdf'),(70,'email_employer'),(64,'pattern_public_formats'),(44,'email_archive')]
                elif email=='strong':
                    choices += [(70,'email_employer'),(63,'email_pdf'),(51,'pattern_disagreement'),(39,'email_archive')]
            if office!='published':choices += [(55,'office_direct'),(40,'office_trade')]
            if not t.get('profile_confirmed'):choices += [(52,'profile_confirmation')]
            # Do not let generic channels count as resolved. Prefer no-email cases when
            # otherwise comparable; give fresh source types priority over repeated ones.
            if email=='none':choices=[(v+3,m) for v,m in choices]
        choices=[(v+(method_bonus(m,method_stats or {}) if m!="baseline" else 0),m) for v,m in choices if m not in tried]
        if not choices:
            deferred.append(dict(id=i,reason='available distinct methods exhausted or channels covered'));continue
        priority,method=max(choices,key=lambda a:(a[0],a[1]))
        category,reason=METHODS[method]
        queue.append(dict(id=i,method=method,category=category,priority=priority,
                          reason=reason,queries=searches(t,method)))
    queue.sort(key=lambda a:(-a['priority'],str(a['id'])))
    return dict(actions=queue[:budget],pending=[dict(id=a['id'],next_method=a['method'],reason='round budget') for a in queue[budget:]],deferred=deferred)

def diagnose(rows):
    """For separately authorized frozen evaluation only, no address or identity needed."""
    counts=Counter()
    for x in rows:
        if x.get('reference_present') is not True:
            counts['unscored_reference_missing']+=1;continue
        if x.get('top1_match') is True:
            counts['first_choice_match']+=1;continue
        if x.get('top3_match') is True:
            counts['ranking_error']+=1;continue
        if x.get('candidate_count',0):
            if x.get('scope') in ('affiliate','wrong_entity','wrong_domain'):
                counts['domain_scope_error']+=1
            else:counts['wrong_shortlist']+=1
        elif x.get('identity')!='current' and x.get('identity')!='probable':
            counts['identity_gap']+=1
        elif x.get('domain_status')!='confirmed':
            counts['domain_gap']+=1
        else:counts['pattern_or_publication_gap']+=1
    return dict(counts)

if __name__=='__main__':
    with open(sys.argv[1],encoding='utf-8') as f:d=json.load(f)
    out=diagnose(d['evaluation']) if 'evaluation' in d else method_summary(d['targets']) if d.get('mode')=='method_summary' else next_round(d['targets'],d.get('budget',10),{} if d.get('blind') else d.get('method_stats'))
    print(json.dumps(out,indent=2))
