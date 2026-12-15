'use strict';
let token='', cursor=null, generation=0, csrf='', sessionMode=false, adminTools=true;
const $=id=>document.getElementById(id);
const text=(tag,value)=>{const e=document.createElement(tag);e.textContent=value;return e;};
async function api(path,body){const g=generation;const headers=sessionMode?{'X-CSRF-Token':csrf}:{Authorization:'Bearer '+token};if(body)headers['Content-Type']='application/json';const r=await fetch('/v1/'+path,{method:body?'POST':'GET',headers,body:body?JSON.stringify(body):undefined,cache:'no-store'});if(g!==generation)throw Error('Session changed');if(!r.ok)throw Error('Request failed: '+r.status);const data=await r.json();if(g!==generation)throw Error('Session changed');return data;}
async function run(fn){try{await fn();$('status').textContent='Ready';}catch(e){$('status').textContent=e.message;}}
function applySession(s){csrf=s.csrf;adminTools=(s.roles||[]).includes('owner');for(const id of ['operations','watch-section','publisher-candidates','email-intelligence','native-email-panel'])$(id).hidden=!adminTools;}
function clear(){if($('native-email-panel')){$('native-email-panel').hidden=true;$('native-address').value='';$('native-result').hidden=true;$('native-status').textContent='Ready to check one address.';$('native-check').disabled=false;}activeLead='';for(const id of ['accounts','dossier','graph','signals','health','lead-results','contact-results','publisher-results','email-research-results','watch-results'])$(id).replaceChildren();cursor=null;$('next').disabled=true;leadGeneration++;$('lead-progress').textContent='No request started';$('restore-request').value='';$('cancel-leads').disabled=true;}
function show(items){$('accounts').replaceChildren();for(const x of items){const tr=document.createElement('tr');tr.append(text('td',x.label||x.company),text('td',x.kind||'Search result'));const td=document.createElement('td'),b=text('button','View');b.addEventListener('click',()=>run(()=>detail(x.id)));td.append(b);tr.append(td);$('accounts').append(tr);}}
async function load(after=''){const r=await api('accounts?limit=50&after='+encodeURIComponent(after));show(r.items);cursor=r.next;$('next').disabled=!cursor;await loadTitles();}
async function detail(id){const p='accounts/'+encodeURIComponent(id);const [d,g,s]=await Promise.all([api(p),api(p+'/graph'),api(p+'/signals')]);$('dossier').replaceChildren(text('h3',d.company),text('p','Qualification: '+d.qualification.status));for(const c of d.claims){$('dossier').append(text('p',c.field+' — '+JSON.stringify(c.value)+' | '+c.locator+' | '+c.observed_at));}$('graph').replaceChildren(...g.relationships.map(x=>text('li',x.entity_id+' (depth '+x.depth+', evidence '+x.via_claim+')')));$('signals').replaceChildren(...s.items.map(x=>text('li',x.type+' — '+x.hypothesis+' (unconfirmed; '+x.evidence_id+')')));}
$('connect').onclick=()=>run(async()=>{generation++;clear();token=$('token').value;$('token').value='';await load();$('native-email-panel').hidden=false;});
$('disconnect').onclick=()=>{generation++;token='';$('token').value='';clear();$('status').textContent='Not connected';};
$('search').onclick=()=>run(async()=>{const r=await api('search',{query:$('query').value});show(r.items);cursor=null;$('next').disabled=true;});
$('all').onclick=()=>run(()=>load());$('next').onclick=()=>run(()=>load(cursor||''));
$('operations').onclick=()=>run(async()=>{$('health').textContent=JSON.stringify(await Promise.all([api('sources'),api('jobs')]),null,2);});

$('signout').onclick=()=>run(async()=>{const r=await fetch('/auth/logout',{method:'POST',headers:{'X-CSRF-Token':csrf}});if(!r.ok)throw Error('Sign-out failed');generation++;csrf='';clear();location.reload();});
(async()=>{try{const mode=await (await fetch('/auth/mode',{cache:'no-store'})).json();sessionMode=mode.mode!=='legacy_bearer';$('session-ui').hidden=!sessionMode;$('session-ui').querySelector('a').hidden=mode.mode==='komova_session';$('komova-ui').hidden=mode.mode!=='komova_session';$('bearer-ui').hidden=sessionMode;if(sessionMode){const r=await fetch('/auth/session',{cache:'no-store'});if(r.ok){applySession(await r.json());await run(()=>load());}}}catch(e){$('status').textContent='Authentication unavailable';}})();

let leadGeneration=0, activeLead='';
async function loadTitles(){
  if($('lead-titles').options.length)return;
  const r=await api('titles');
  for(const t of r.items){const o=text('option',t.label);o.value=t.id;o.selected=['finance.cfo','finance.director','finance.controller','exec.md'].includes(t.id);$('lead-titles').append(o);}
}
function renderResearch(r){$('research-progress').textContent=r.state+' | Stage errors: '+JSON.stringify(r.stage_errors||{})+' | '+JSON.stringify(r.jobs||{})+' | Candidate observations: '+(r.candidate_observations||0)+' | New publisher proposals: '+(r.publisher_discovery?.publisher_candidates||0)+' | Live searches: '+(r.publisher_discovery?.live_queries_completed||0);}
function renderLead(r){
  if(r.research)renderResearch(r.research);
  $('lead-progress').textContent=r.state+' — '+r.scanned+' accounts examined; '+r.qualified.length+' / '+r.target+' qualified; '+r.provisional.length+' provisional. Existing graph only.';
  $('lead-results').replaceChildren();
  for(const [label,items] of [['Qualified',r.qualified],['Provisional — further evidence required',r.provisional]]){
    $('lead-results').append(text('h3',label));
    for(const x of items){const p=document.createElement('p');p.append(text('strong',x.company),text('span',' — '+x.qualification.status+'; '+x.qualification.reasons.join('; ')));
      for(const c of x.contacts)p.append(text('span',' | '+c.kind+': '+c.value+' (company channel)'));
      if(!x.contacts.length)p.append(text('span',' | Public business contact not yet evidenced'));
      const b=text('button','View graph evidence');b.onclick=()=>run(()=>detail(x.id));p.append(b);$('lead-results').append(p);}
  }
}
async function advanceLead(id,epoch){
  let r=await api('lead-requests/'+encodeURIComponent(id));
  while(epoch===leadGeneration){
    renderLead(r);$('cancel-leads').disabled=!['queued','running'].includes(r.state);
    if(!['queued','running'].includes(r.state))break;
    r=await api('lead-requests/'+encodeURIComponent(id)+'/advance',{});
  }
  if(epoch!==leadGeneration||r.state!=='completed')return;
  // No indefinite polling. A blocked worker or required evidence approval is
  // a visible terminal limitation, not a successful research operation.
  for(let i=0;i<90&&epoch===leadGeneration;i++){
    const s=await api('lead-requests/'+encodeURIComponent(id)+'/research');
    if(epoch!==leadGeneration)return;
    renderResearch(s);
    if(!['pending','running','queued','discovering'].includes(s.state))break;
    if(i===89){$('research-progress').append(text('span',' | Still running; use refresh to resume tracking.'));break;}
    await new Promise(resolve=>setTimeout(resolve,2000));
  }
  if(epoch!==leadGeneration)return;
  try{await showReviewed(id,epoch);}catch(e){if(epoch===leadGeneration)$('contact-results').replaceChildren(text('p','Reviewed professional results unavailable: '+e.message));}
}
$('generate').onclick=()=>run(async()=>{
  const epoch=++leadGeneration;
  const body={query:$('lead-query').value,count:Number($('lead-count').value),sectors:Array.from(document.querySelectorAll('.sector:checked'),x=>x.value),title_ids:Array.from($('lead-titles').selectedOptions,x=>x.value),custom_titles:[...new Set([...($('custom-title').value.trim()?[$('custom-title').value.trim()]:[]),...Array.from($('vocabulary-results').selectedOptions,x=>x.value)])],contacts_per_company:Number($('lead-contacts').value),department:Array.from($('lead-department').selectedOptions,x=>x.value),seniority:Array.from($('lead-seniority').selectedOptions,x=>x.value),location:'IE',company_size:[Number($('size-min').value),Number($('size-max').value)],target_fields:Array.from(document.querySelectorAll('.target-field:checked'),x=>x.value),free_only:true,match_mode:$('title-mode').value,only_new:$('only-new').checked,request_key:crypto.randomUUID()};
  const r=await api('lead-requests',body);if(epoch!==leadGeneration)return;
  activeLead=r.id;$('restore-request').value=r.id;await advanceLead(r.id,epoch);
});
$('cancel-leads').onclick=()=>run(async()=>{++leadGeneration;if(activeLead)renderLead(await api('lead-requests/'+encodeURIComponent(activeLead)+'/cancel',{}));$('cancel-leads').disabled=true;});
$('restore-leads').onclick=()=>run(async()=>{const epoch=++leadGeneration;const id=$('restore-request').value.trim();const r=await api('lead-requests/'+encodeURIComponent(id));activeLead=id;if(r.state==='cancelled')await api('lead-requests/'+encodeURIComponent(id)+'/resume',{});await advanceLead(id,epoch);});

$('kw-login').onclick=()=>run(async()=>{
 const password=$('kw-password').value;$('kw-password').value='';
 const r=await fetch('/auth/komova/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:$('kw-email').value,password})});
 if(!r.ok)throw Error('Komova login failed');
 generation++;clear();const session=await fetch('/auth/session',{cache:'no-store'});if(!session.ok)throw Error('Session unavailable');
 applySession(await session.json());await load();
});
async function showReviewed(id,epoch){
 const r=await api('lead-requests/'+encodeURIComponent(id)+'/contacts');
 if(epoch!==leadGeneration)return;
 $('contact-results').replaceChildren();
 for(const x of r.items){const p=document.createElement('p');p.append(text('strong',x.company_name),text('span',' | '+[x.contact_display_name,x.contact_job_title,x.contact_email_address,x.contact_phone_number?'Direct work line: '+x.contact_phone_number:'',x.department_phone_number?'Department: '+x.department_phone_number:'',x.company_phone_number?'Reception: '+x.company_phone_number:'',x.company_email_address?'Company email: '+x.company_email_address:'',x.department_email_address?'Department email: '+x.department_email_address:'',x.company_contact_page_url?'Company contact page: '+x.company_contact_page_url:''].filter(Boolean).join(' | ')));
 if(x.contact_linkedin_profile_url){const a=text('a','LinkedIn profile');a.href=x.contact_linkedin_profile_url;a.target='_blank';a.rel='noopener noreferrer';p.append(a);}
 if(adminTools&&x.canonical_company_id){const watch=text('button',x.canonical_person_id?'Watch this professional':'Watch this company');watch.onclick=()=>run(async()=>{if(epoch!==leadGeneration)throw Error('Request changed');await api('watchlists',{request_id:id,account_ids:[x.canonical_company_id],person_id:x.canonical_person_id||null,interval_days:Number($('watch-interval').value),lifetime_days:60});await showWatches();});p.append(watch);}
 $('contact-results').append(p);}
}
$('reviewed-contacts').onclick=()=>run(async()=>{if(!activeLead)throw Error('Select a lead request');await showReviewed(activeLead,leadGeneration);});
$('export-contacts').onclick=()=>run(async()=>{
 if(!activeLead)throw Error('Select a lead request');
 const g=generation;
 const h=sessionMode?{'X-CSRF-Token':csrf}:{Authorization:'Bearer '+token};
 const r=await fetch('/v1/lead-requests/'+encodeURIComponent(activeLead)+'/spreadsheet',{method:'GET',headers:h,cache:'no-store'});
 if(!r.ok||g!==generation)throw Error('Export unavailable');
 const blob=await r.blob();if(g!==generation)throw Error('Session changed');
 const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='komodoworks-leads.xlsx';a.click();URL.revokeObjectURL(url);
});

$('run-research').onclick=()=>run(async()=>{if(!activeLead)throw Error('Select a lead request');renderResearch(await api('lead-requests/'+encodeURIComponent(activeLead)+'/research',{}));});
$('refresh-research').onclick=()=>run(async()=>{if(!activeLead)throw Error('Select a lead request');renderResearch(await api('lead-requests/'+encodeURIComponent(activeLead)+'/research'));});
$('cancel-research').onclick=()=>run(async()=>{if(!activeLead)throw Error('Select a lead request');renderResearch(await api('lead-requests/'+encodeURIComponent(activeLead)+'/research-cancel',{}));});

$('publisher-candidates').onclick=()=>run(async()=>{
 if(!activeLead)throw Error('Select a lead request');
 const g=generation,r=await api('lead-requests/'+encodeURIComponent(activeLead)+'/publisher-candidates');
 if(g!==generation)return;
 $('publisher-results').replaceChildren();
 for(const x of r.items){
   const p=document.createElement('p');
   const a=text('a',x.url);a.href=x.url;a.target='_blank';a.rel='noopener noreferrer';
   p.append(a,text('span',' | '+x.relationship+' | '+x.approval_state+' | Proposal '+x.id));
   $('publisher-results').append(p);
 }
 if(!r.items.length)$('publisher-results').append(text('p','No publisher proposals available.'));
});

$('email-intelligence').onclick=()=>run(async()=>{
 if(!activeLead)throw Error('Select a lead request');
 const g=generation,r=await api('lead-requests/'+encodeURIComponent(activeLead)+'/email-intelligence');
 if(g!==generation)return;
 $('email-research-results').replaceChildren();
 for(const x of r.items){
   $('email-research-results').append(text('h3',x.company||x.company_id));
   for(const p of x.people){
     $('email-research-results').append(text('p',p.professional_name+' | '+p.final_enrichment_status));
     for(const candidate of p.ranked_candidates){
       const line=document.createElement('p');
       line.append(text('span',candidate.email+' | '+candidate.classification+' | domain: '+candidate.domain_validation.status+' | mailbox: '+candidate.mailbox_verification));
       $('email-research-results').append(line);
     }
     if(p.unresolved_conflicts.length)$('email-research-results').append(text('p',p.unresolved_conflicts.join('; ')));
   }
 }
});

$('vocabulary-search').onclick=()=>run(async()=>{
 const r=await api('title-vocabulary?q='+encodeURIComponent($('vocabulary-query').value));
 const picked=new Set(Array.from($('vocabulary-results').selectedOptions,x=>x.value));
 const options=new Map(Array.from($('vocabulary-results').selectedOptions,x=>[x.value,x.textContent]));
 for(const v of r.items)if(v.label.length<=100)options.set(v.label,v.label+' ('+v.source+')');
 $('vocabulary-results').replaceChildren();
 for(const [value,label] of options){const o=text('option',label);o.value=value;o.selected=picked.has(value);$('vocabulary-results').append(o);}
 if(!r.items.length)$('status').textContent='No imported occupation labels available';
});


async function showWatches(){
 const g=generation,r=await api('watchlists');
 if(g!==generation)return;
 $('watch-results').replaceChildren();
 for(const x of r.items){
   const p=document.createElement('p'),scope=JSON.parse(x.scope_json);
   p.append(text('span',(scope.person_id?'Professional':'Company')+' watch | '+x.state+' | '+x.interval_days+' day interval'));
   if(x.last_request)p.append(text('span',' | Last request: '+x.last_request));
   if(x.state!=='suppressed'&&x.state!=='cancelled'){
     const events=text('button','Reviewed change digest');events.onclick=()=>run(async()=>{
       const digest=await api('watchlists/'+encodeURIComponent(x.id)+'/events');
       if(g!==generation)return;
       const target=document.createElement('div');target.append(text('p',digest.state));
       for(const event of digest.events)target.append(text('p',event.kind+' | '+event.occurred_at+' | Evidence: '+event.evidence_ids.join(', ')));
       if(!digest.events.length)target.append(text('p','No confirmed departure evidence.'));
       if(digest.truncated)target.append(text('p','Digest limited; review additional evidence.'));
       p.append(target);
     });p.append(events);
   }
   const action=(label,path,body)=>{const b=text('button',label);b.onclick=()=>run(async()=>{await api('watchlists/'+encodeURIComponent(x.id)+'/'+path,body);await showWatches();});p.append(b);};
   if(x.state==='enabled'){action('Check now','check',{request_key:crypto.randomUUID()});action('Pause','pause',{});}
   action('Cancel','cancel',{});
   if(x.state==='cancelled')action('Delete','delete',{});
   $('watch-results').append(p);
 }
 if(!r.items.length)$('watch-results').append(text('p','No saved watchlists.'));
}
$('refresh-watches').onclick=()=>run(showWatches);


// Native check: server-side owner authorization; no raw mailbox probing.
$('native-email-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const address=$('native-address').value.trim(),g=generation,button=$('native-check');
  button.disabled=true;$('native-result').hidden=true;
  $('native-status').textContent='Checking address format and mail routing…';
  const labels={MAIL_ROUTING_PRESENT:'Mail routing present',NO_MAIL_SERVICE:'No mail service',DOMAIN_NOT_FOUND:'Domain not found',DNS_TEMPORARY_FAILURE:'Temporarily unavailable',DNS_CHECK_BLOCKED:'DNS check blocked',NOT_CHECKED:'Not checked'};
  try{
    const r=await api('native-email-check',{address});
    if(g!==generation)return;
    $('native-format').textContent=r.syntax==='valid'?'Valid format':'Invalid format';
    $('native-format').dataset.state=r.syntax==='valid'?'pass':'fail';
    $('native-routing').textContent=labels[r.routing]||'Unknown';
    $('native-routing').dataset.state=r.routing==='MAIL_ROUTING_PRESENT'?'pass':['NO_MAIL_SERVICE','DOMAIN_NOT_FOUND'].includes(r.routing)?'fail':'neutral';
    $('native-mailbox').textContent='Not checked';
    $('native-catchall').textContent='Unknown';
    $('native-result').hidden=false;
    $('native-status').textContent=r.syntax==='valid'?'Native check complete. Mail routing does not establish mailbox existence.':'The address format or domain is unsupported.';
  }catch(e){if(g===generation)$('native-status').textContent='Check unavailable. '+e.message;}
  finally{if(g===generation)button.disabled=false;}
});
