"""Generate individual public research searches. No network or outreach."""
import re, json, sys

def irish(number):
    s=re.sub(r'[ ().-]', '', number)
    s=re.sub(r'^(?:00353|\+353)0?', '0', s)
    return s if re.fullmatch(r'0[1-9]\d{7,8}',s) else None

def phone_status(number, named, shared, other):
    """Reviewers supply attributable business numbers, company lines and other owners."""
    key=irish(number)
    if not key:return 'review format'
    if any(key==irish(v) for v in [*shared,*other]):return 'shared or conflicting'
    if any(key==irish(v) for v in named):return 'named business listing, exclusivity unknown'
    return 'unattributed'

def plan(company,domain,person,number=None):
    if not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',domain):raise ValueError('host')
    if any(not x.strip() or any(c in x for c in '"\r\n') for x in (company,person)):raise ValueError('name')
    p='"'+person.replace('’',"'")+'"'
    c='"'+company+'"'
    q={'phone':f'{p} {c} ("mobile" OR "mob" OR "+353 8" OR "087" OR "086" OR "085" OR "089" OR "083")',
       'attribution':f'{p} "@{domain}" (contact OR email OR mail) -site:rocketreach.co -site:zoominfo.com',
       'sector':f'{c} "@{domain}" ("exhibitor" OR "finalist" OR "supplier directory" OR "delegate")',
       'email_examples':f'"@{domain}" (filetype:pdf OR "directory" OR "contact" OR "catalogue" OR "conference")',
       'email_format_hint':f'{c} "{domain}" ("email format" OR "email pattern" OR "email convention")',
       'name_resolution':f'{p} {c} ("finance" OR "director" OR "manager" OR "accountant" OR "profile")',
       'direct_office':f'{p} {c} ("direct dial" OR "direct line" OR "extension" OR "ext" OR "DDI")',
       'role':f'{c} ("finance director" OR "financial controller" OR "managing director" OR "owner")',
       'team':f'site:{domain} "@{domain}" ("team" OR "contact" OR filetype:pdf)'}
    if number:
        n=irish(number)
        if not n:raise ValueError('Irish business number')
        q['reuse']=f'"{n}" OR "+353{n[1:]}" OR "{n[:3]} {n[3:6]} {n[6:]}" OR "+353 {n[1:3]} {n[3:6]} {n[6:]}"'
    return q

if __name__=='__main__':print(json.dumps(plan(*sys.argv[1:]),indent=2))
