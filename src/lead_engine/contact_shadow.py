"""Count research-parser overlap on already approved documents. No graph writes."""

from .titles import match_title


def measure(manifest, allowed, first_party, company, pages, observed, blocked):
    """Only compare unrestricted company requests with all four channel permissions."""
    if (not first_party or not pages
            or not {'role','profile','email','phone'} <= allowed or manifest['person_id']
            or manifest['department'] or manifest['seniority']):
        return None
    from .profile_recovery import recover, source_host
    from .research_evidence import person_key

    domain = manifest['domain']
    snapshots = [dict(url=url, html=raw.decode('utf-8',errors='replace'))
                 for url,raw in pages[:8] if source_host(url)==domain and len(raw)<=2_000_000]
    if not snapshots:
        return None
    item = dict(company_name=company, company_domain=domain, id='shadow')
    report = recover(item, snapshots, [], 'UNKNOWN', shortlist=True, infer=False)

    def eligible(name, role):
        if match_title(role, manifest['title_ids'], manifest['match_mode'], manifest['custom_titles']):
            return person_key(name)

    active = {eligible(name, role) for name,role in observed} - {None}
    pending = set()
    for row in report['rows']:
        name = row['contact_first_name']+' '+row['contact_last_name']
        role = row['contact_job_title']
        who = eligible(name, role)
        if who and not blocked(name, role):
            pending.add(who)
    return dict(pages=len(snapshots), observed=len(active), shortlisted=len(pending),
                overlap=len(active & pending), additional=len(pending-active))
