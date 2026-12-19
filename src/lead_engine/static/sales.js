'use strict';
const $=id=>document.getElementById(id);
const el=(tag,txt=null,cls=null)=>{const n=document.createElement(tag);if(txt!==null)n.textContent=String(txt);if(cls)n.className=cls;return n};
const add=(parent,...nodes)=>{parent.append(...nodes);return parent};
const btn=(label,fn,cls='outline')=>{const b=el('button',label,cls);b.type='button';b.addEventListener('click',()=>run(fn));return b};
const link=(label,href,cls)=>{let a=el('a',label,cls);a.href=href;return a};
const label=(s)=>String(s||'').replaceAll('_',' ').replace(/\b[a-z]/g,c=>c.toUpperCase());
const formatDate=v=>{if(!v)return 'Unknown';let d=new Date(v);return Number.isNaN(d.getTime())?String(v):d.toLocaleString('en-IE',{dateStyle:'medium',timeStyle:v.includes('T')?'short':undefined})};
const stages=['new','attempted','conversation','meeting_booked','qualified_meeting','proposal','won','lost'];
const outcomes=['not_reached','connected','callback','wrong_number','wrong_person','not_interested','do_not_contact','meeting_booked','note'];
const routesOwner=[['overview','Overview','◫'],['market','Market','▤'],['people','Decision-makers','◎'],['review','Review & assign','✓'],['pipeline','Pipeline','▥'],['tasks','Follow-ups','◷'],['team','Team','◉'],['research','Research','◇']];
const routesRep=[['overview','Today','◫'],['market','My accounts','▤'],['tasks','Follow-ups','◷'],['pipeline','My pipeline','▥'],['performance','My performance','▥']];
let mode='',token='',csrf='',session=null,epoch=0,pageEpoch=0,detailEpoch=0,route='overview',filter={q:'',stage:'',offset:0},toastTimer,working=false;
function status(message,error=false){$('login-status').textContent=message;$('login-status').className='notice'+(error?' error':'')}
function toast(message,error=false){$('toast').hidden=false;$('toast').textContent=message;$('toast').className='toast'+(error?' error':'');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,5000)}
async function run(fn){try{await fn()}catch(err){if(err.message==='Session changed')return;if($('workspace').hidden)status(err.message,true);else toast(err.message,true)}}
async function request(path,body,raw=false){
  const at=epoch,headers={Accept:'application/json'};
  if(mode==='legacy_bearer')headers.Authorization='Bearer '+token;else if(body!==undefined)headers['X-CSRF-Token']=csrf;
  if(body!==undefined)headers['Content-Type']='application/json';
  const r=await fetch(path,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),cache:'no-store',credentials:'same-origin'});
  if(at!==epoch)throw Error('Session changed');
  if(r.status===401&&!raw){reset();throw Error('Session expired. Please sign in again.')}
  if(!r.ok){let detail;try{detail=(await r.json()).detail}catch{}throw Error(typeof detail==='string'?detail:'Unable to complete request ('+r.status+').')}
  const data=await r.json();if(at!==epoch)throw Error('Session changed');return data;
}
const api=(path,body)=>request('/v1/sales/'+path,body);
const isOwner=()=>session?.role==='owner';
function reset(){epoch++;pageEpoch++;token='';csrf='';session=null;$('workspace').hidden=true;$('login').hidden=false;$('screen').replaceChildren();$('detail').replaceChildren();$('detail').hidden=true;$('navigation').replaceChildren();$('identity-detail').textContent='';$('login-password').value='';$('access-token').value='';$('toast').hidden=true;status('Not connected')}
async function enter(){
  if(mode!=='legacy_bearer'){const r=await request('/auth/session',undefined,true);csrf=r.csrf}
  session=await api('session');$('login').hidden=true;$('workspace').hidden=false;$('identity-role').textContent=session.role==='owner'?'Owner':session.role==='sales_rep'?'Sales representative':'Research access';$('identity-detail').textContent=session.subject;
  filter={q:'',stage:'',offset:0};route='overview';renderNavigation();await navigate('overview')
}
async function boot(){
  try{const r=await fetch('/auth/mode',{cache:'no-store'});if(!r.ok)throw Error('Sign-in unavailable');mode=(await r.json()).mode;
    $('auth-oidc').hidden=mode!=='oidc_session';$('auth-komova').hidden=mode!=='komova_session';$('auth-bearer').hidden=mode!=='legacy_bearer';
    status('Not connected');if(mode!=='legacy_bearer'){try{await enter()}catch{reset()}}
  }catch{status('Authentication unavailable. Please try again later.',true)}
}
$('auth-komova').addEventListener('submit',e=>{e.preventDefault();run(async()=>{let password=$('login-password').value;$('login-password').value='';status('Signing in…');const r=await fetch('/auth/komova/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:$('login-email').value,password}),credentials:'same-origin',cache:'no-store'});password='';if(!r.ok)throw Error('Sign-in failed. Check your account and try again.');await enter()})});
$('auth-bearer').addEventListener('submit',e=>{e.preventDefault();run(async()=>{token=$('access-token').value;$('access-token').value='';await enter()})});
$('logout').addEventListener('click',()=>run(async()=>{if(mode!=='legacy_bearer')await request('/auth/logout',{});reset()}));
$('mobile-nav').addEventListener('click',()=>{let open=$('navigation').classList.toggle('open');$('mobile-nav').setAttribute('aria-expanded',String(open))});
function renderNavigation(){
  const nav=$('navigation');nav.replaceChildren();let items=session.role==='owner'?routesOwner:session.role==='sales_rep'?routesRep:[['research','Research','◇']];
  for(const [id,title,icon] of items){let b=btn('',()=>navigate(id),'nav-button');add(b,el('span',icon,'nav-icon'),el('span',title));b.dataset.route=id;if(id===route)b.setAttribute('aria-current','page');nav.append(b)}
}
function head(title,description,action){let h=el('div',null,'screen-head'),body=add(el('div'),el('h1',title),el('p',description));h.append(body);if(action)h.append(action);return h}
function empty(title,description,action){let b=add(el('div',null,'empty'),el('h3',title),el('p',description));if(action)b.append(action);return b}
function tag(text,cls=''){return el('span',text,'tag '+cls)}
function metric(title,value){return add(el('div',null,'metric'),el('div',title,'metric-label'),el('div',String(value),'metric-value'))}
function pipeline(counts){const panel=add(el('section',null,'panel'),el('h2','Pipeline'));const total=Math.max(1,...Object.values(counts||{}));for(const s of stages){let progress=el('progress');progress.max=total;progress.value=counts[s]||0;progress.setAttribute('aria-label',label(s));panel.append(add(el('div',null,'pipeline-row'),el('span',label(s)),add(el('div',null,'bar'),progress),el('b',counts[s]||0)))}return panel}
function safeExternal(url){try{let u=new URL(url);return u.protocol==='https:'&&!u.username&&!u.password?u.href:null}catch{return null}}
function source(url,title){let v=safeExternal(url);if(!v)return el('span','Source unavailable','muted');let a=link(title,v);a.target='_blank';a.rel='noopener noreferrer';return a}
function table(headers,items){let t=el('table'),h=el('tr');headers.forEach(x=>{let th=el('th',x);th.scope='col';h.append(th)});t.append(add(el('thead'),h));let b=el('tbody');for(let row of items){let tr=el('tr');for(let value of row){let cell=el('td');cell.append(value instanceof Node?value:document.createTextNode(String(value??'—')));tr.append(cell)}b.append(tr)}t.append(b);return add(el('div',null,'table-wrap'),t)}
function input(type,placeholder='',value=''){let i=el('input');i.type=type;if(placeholder)i.placeholder=placeholder;if(value!==undefined)i.value=value;return i}
function field(name,control){let f=el('div',null,'field'),l=el('label',name);control.id='f-'+crypto.randomUUID();l.htmlFor=control.id;return add(f,l,control)}
function choose(values,current=''){let s=el('select');for(const v of values){let [key,caption]=Array.isArray(v)?v:[v,label(v)];let o=el('option',caption);o.value=key;s.append(o)}s.value=current;return s}
function formCard(title,children,buttonText,submit){let f=el('form');let b=el('button',buttonText,'primary');b.type='submit';f.append(...children,b);f.addEventListener('submit',e=>{e.preventDefault();if(working)return;working=true;b.disabled=true;run(submit).finally(()=>{working=false;b.disabled=false})});return add(el('div',null,'form-card'),el('h3',title),f)}
function issue(){return crypto.randomUUID()}
function closeDetail(){detailEpoch++;$('detail').hidden=true;$('detail').replaceChildren()}
async function navigate(next,keep=false){
  let current=++pageEpoch;route=next;if(!keep)filter={q:'',stage:'',offset:0};closeDetail();renderNavigation();$('navigation').classList.remove('open');$('mobile-nav').setAttribute('aria-expanded','false');
  $('breadcrumb').textContent=(isOwner()?routesOwner:routesRep).find(x=>x[0]===next)?.[1]||'Research';
  $('screen').replaceChildren(el('p','Loading…','muted'));
  if(session.role==='research'||next==='research'){
    if(current!==pageEpoch)return;
    $('screen').replaceChildren(head('Research','The existing KLI discovery and evidence review tools remain available to authorised research users.'),empty('Market research tools','Open the existing KLI workspace to generate or review research, inspect evidence and monitor jobs.',link('Open KLI research','/research','button primary')));
    if(isOwner()&&session.enabled){
      let corrections=await api('corrections');if(current!==pageEpoch)return;
      $('screen').append(el('h2','Contact corrections'));
      if(!corrections.items.length)$('screen').append(empty('No outstanding corrections','Representative feedback will appear here for review.'));
      for(const row of corrections.items){
        let reason=el('textarea');reason.required=true;let decision=choose([['keep_for_research','Retain for research'],['block_contact','Block contact'],['dismiss','Dismiss']]);
        let card=formCard(row.company,[el('p',row.note),el('p',formatDate(row.at),'small muted'),btn('Open account',()=>openAccount(row.account_id)),field('Decision',decision),field('Review reason',reason)],'Resolve correction',async()=>{await api('corrections/'+encodeURIComponent(row.id)+'/review',{decision:decision.value,reason:reason.value});toast('Correction reviewed');await navigate('research')});$('screen').append(card)
      }
    }return;
  }
  if(!session.enabled){$('screen').replaceChildren(head('Sales workspace','Your private sales data has not been enabled.'),empty('Awaiting configuration','An approved sales projection and private graph import must be configured before accounts are available.',isOwner()?link('Open research','/research','button primary'):undefined));return}
  let nodes=[];
  if(next==='overview'||next==='performance'||next==='pipeline'){
    const data=await api('overview');if(current!==pageEpoch)return;
    const title=next==='pipeline'?'Sales pipeline':next==='performance'?'My performance':isOwner()?'Sales overview':'Today';
    const desc=next==='pipeline'?'Track commercial progress from initial outreach to customer.':next==='performance'?'Actual recorded activity and outcomes.':isOwner()?'Review your market, assignments and sales progress.':'Your assigned accounts and due follow-ups.';
    nodes.push(head(title,desc,btn(isOwner()?'Review accounts':'Open my accounts',()=>navigate(isOwner()?'review':'market'),'primary')));
    let grid=el('div',null,'metric-grid');
    if(next==='performance')add(grid,metric('Connected',data.outcomes.connected||0),metric('Meetings booked',data.outcomes.meeting_booked||0),metric('Follow-ups due',data.due_tasks),metric('Assigned accounts',data.assigned));
    else add(grid,metric('Accounts',data.accounts),metric(isOwner()?'Awaiting review':'Assigned',isOwner()?data.pending_review:data.assigned),metric('Follow-ups due',data.due_tasks),metric('Meetings booked',data.outcomes.meeting_booked||0));
    nodes.push(grid);
    let aside=add(el('section',null,'panel'),el('h2',isOwner()?'Contact activity':'Next actions'));
    if(isOwner()){for(const o of outcomes){aside.append(add(el('div',null,'split'),el('p',label(o),'small muted'),el('strong',data.outcomes[o]||0)))}aside.append(el('hr'));aside.append(el('p',data.import?'Graph version '+data.import.version+' · '+formatDate(data.import.imported_at):'No approved market snapshot imported.','small muted'))}
    else{aside.append(el('p',data.due_tasks+' follow-ups due'));aside.append(btn('View follow-ups',()=>navigate('tasks'),'primary'))}
    nodes.push(add(el('div',null,'two-col'),pipeline(data.stages),aside));
    if(next==='overview'&&!isOwner()){const due=await api('tasks');if(current!==pageEpoch)return;nodes.push(el('h2','Follow-ups'),taskTable(due.items.slice(0,8)));let list=await api('accounts?limit=8');if(current!==pageEpoch)return;nodes.push(el('h2','Assigned accounts'),accountTable(list.items))}
    if(next==='pipeline'){let list=await api('accounts?limit=50');if(current!==pageEpoch)return;nodes.push(el('h2','Account stages'),accountTable(list.items))}
  }else if(next==='market'||next==='review'){
    const title=next==='review'?'Review & assign':isOwner()?'Market intelligence':'My accounts';
    nodes.push(head(title,next==='review'?'Review attributed contact evidence and confirm fit before assigning prospects.':'Browse the approved operational account inventory.'));
    let search=input('search','Find a company',filter.q);let stage=choose([['','All stages'],...stages],filter.stage);let bar=el('form',null,'toolbar');add(bar,field('Company',search),field('Stage',stage));let searchButton=el('button','Apply filters','primary');searchButton.type='submit';bar.append(searchButton);bar.addEventListener('submit',e=>{e.preventDefault();filter={q:search.value,stage:stage.value,offset:0};run(()=>navigate(next,true))});nodes.push(bar);
    const data=await api('accounts?'+new URLSearchParams({q:filter.q,stage:filter.stage,review:next==='review'?'pending':'all',offset:String(filter.offset),limit:'50'}));if(current!==pageEpoch)return;
    nodes.push(accountTable(data.items));let pager=el('div',null,'pagination');if(filter.offset) pager.append(btn('Previous',()=>{filter.offset=Math.max(0,filter.offset-50);return navigate(next,true)}));pager.append(el('span',data.items.length? 'Showing '+(filter.offset+1)+'–'+(filter.offset+data.items.length):'No results'));if(data.next!==null)pager.append(btn('Next',()=>{filter.offset=data.next;return navigate(next,true)}));nodes.push(pager);
  }else if(next==='people'){
    nodes.push(head('Decision-makers','Review named professional contacts with source dates and clear evidence status.',btn('Export approved',downloadApproved,'primary')));
    let data=await api('people?offset='+filter.offset);if(current!==pageEpoch)return;
    nodes.push(data.items.length?table(['Person','Company','Role','Channel','Evidence',''],data.items.map(r=>[r.name,r.company,r.title,label(r.channel),tag(r.approved?'Approved':'Review',r.approved?'good':'warn'),btn('Open account',()=>openAccount(r.account_id))])):empty('No contacts to review','Import an approved private market snapshot first.'));
    let pager=el('div',null,'pagination');if(filter.offset)pager.append(btn('Previous',()=>{filter.offset=Math.max(0,filter.offset-50);return navigate(next,true)}));if(data.next!==null)pager.append(btn('Next',()=>{filter.offset=data.next;return navigate(next,true)}));nodes.push(pager);
  }else if(next==='tasks'){
    nodes.push(head('Follow-ups','Open tasks and booked meetings.'));let d=await api('tasks');if(current!==pageEpoch)return;nodes.push(taskTable(d.items));
  }else if(next==='team'){
    nodes.push(head('Team','Grant sales access to existing authenticated account identities, or revoke access immediately.'));
    let d=await api('team');if(current!==pageEpoch)return;
    let subject=input('text','komova:existing-account-id'),name=input('text','Display name');subject.required=name.required=true;
    nodes.push(formCard('Enable representative',[field('Existing identity subject',subject),field('Display name',name),el('p','Create or verify the individual account in the identity provider first. This grants sales access only.','small muted')],'Enable sales access',async()=>{await api('team',{subject:subject.value,label:name.value,active:true,expected_version:0});toast('Representative enabled');await navigate('team')}));
    nodes.push(d.items.length?table(['Representative','Identity','Access',''],d.items.map(r=>[r.label,r.subject,tag(r.active?'Active':'Revoked',r.active?'good':'bad'),btn(r.active?'Revoke':'Re-enable',async()=>{await api('team',{subject:r.subject,label:r.label,active:!r.active,expected_version:r.version});toast('Access updated');await navigate('team')},r.active?'danger':'outline')])):empty('No employees enrolled','Enable an existing identity to assign accounts.'));
  }
  if(current===pageEpoch)$('screen').replaceChildren(...nodes);
}
async function downloadApproved(){
  const at=epoch,headers={};
  if(mode==='legacy_bearer')headers.Authorization='Bearer '+token;
  let r=await fetch('/v1/sales/export',{headers,cache:'no-store',credentials:'same-origin'});
  if(!r.ok||at!==epoch)throw Error('Export unavailable');
  let blob=await r.blob();if(at!==epoch)return;
  let url=URL.createObjectURL(blob),a=link('Download approved contacts',url);a.download='komodoworks-approved-contacts.csv';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),2000)
}
function accountTable(items){if(!items.length)return empty('No accounts here yet',isOwner()?'Import a private market snapshot or change your filters.':'Your manager will assign approved accounts.');
  return table(['Company','Sector','State','Contacts','Stage',''],items.map(r=>[r.label,r.sector||'Unknown',tag(r.blocked?'Blocked':r.approved?'Approved':'Review',r.blocked?'bad':r.approved?'good':'warn'),r.contact_count,label(r.stage),btn('Open',()=>openAccount(r.id))]))}
function taskTable(items){if(!items.length)return empty('No open follow-ups','New follow-ups will appear when you record a callback or meeting.');
  return table(['Account','Task','Due',''],items.map(r=>[r.company,r.label,formatDate(r.due_at),add(el('div',null,'row'),btn('Open',()=>openAccount(r.account_id)),btn('Complete',async()=>{await api('tasks/'+encodeURIComponent(r.id)+'/complete',{expected_version:r.version});toast('Task completed');await navigate(route,true)},'primary'))]))}
function valueString(v){if(typeof v==='string'||typeof v==='number')return String(v);if(Array.isArray(v))return v.join(' – ');if(v&&typeof v==='object'){if(v.summary)return String(v.summary);if(v.lower!==undefined)return v.lower+' – '+(v.upper??'Unknown');return Object.entries(v).map(([k,x])=>label(k)+': '+String(x)).join(' · ')}return 'Unknown'}
function formatRange(v){return Array.isArray(v)?String(v[0])+' – '+(v[1]??'Unknown'):'Unknown'}
async function openAccount(id){
  const current=pageEpoch,revision=++detailEpoch,account=await api('accounts/'+encodeURIComponent(id));if(current!==pageEpoch||revision!==detailEpoch)return;
  const detail=$('detail');detail.hidden=false;detail.replaceChildren();
  add(detail,add(el('div',null,'detail-head'),add(el('div'),el('h2',account.label),el('p',account.sector||'Industry not established','muted'),tag(account.blocked?'Blocked':account.approved?'Approved for sales':'Pending review',account.blocked?'bad':account.approved?'good':'warn')),btn('Close',closeDetail)));
  let left=el('section',null,'detail-section'),right=el('section',null,'detail-section');add(detail,add(el('div',null,'detail-grid'),left,right));
  left.append(el('h3','Business contacts'));
  let checks=[];
  for(const c of account.contacts){let box=el('article',null,'contact-card');
    add(box,add(el('div',null,'name'),el('strong',c.name),tag(label(c.channel),c.channel==='mobile'?'good':' ')),el('p',c.title,'muted small'));
    let val=el('p',c.value,'channel');
    if(c.approved&&!account.blocked){let contactLink=link(c.value,(c.channel==='email'?'mailto:':'tel:')+c.value);val.replaceChildren(contactLink)}
    box.append(val);box.append(el('p',c.approved?'Approved business contact · reachability unverified':'Pending review · not outreach-ready','small muted'));
    box.append(add(el('div',null,'evidence'),source(c.evidence.contact.source,'Contact evidence'),source(c.evidence.role.source,'Role evidence'),el('span','Review by '+c.expires_on,'muted')));
    if(c.evidence.contact.caveat)box.append(el('p',c.evidence.contact.caveat,'small muted'));
    if(isOwner()&&!account.blocked){let check=input('checkbox');check.checked=c.approved;checks.push([c.id,check]);box.append(add(el('label',null,'check'),check,document.createTextNode('Approve this named contact')))}
    left.append(box)
  }
  if(!account.contacts.length)left.append(empty('No current contact channels','Historical, restricted, ambiguous and predicted contacts are not exposed here.'));
  const cls=account.profile.classification||{},profile=el('ul',null,'profile-list');
  for(const [k,v] of [['Industry',cls.subindustry||cls.industries?.join(', ')||'Unknown'],['Employees',formatRange(cls.employees)],['Annual revenue (EUR)',formatRange(cls.revenue_eur)],['Classification checked',cls.checked||'Unknown']])profile.append(add(el('li'),el('b',k),el('span',v)));
  for(const f of account.profile.facts||[]){profile.append(add(el('li'),el('b',label(f.field)),el('span',valueString(f.value)),el('br'),source(f.evidence.source,'Source · '+f.evidence.checked)))}
  right.append(el('h3','Company intelligence'),profile,el('p','Reported facts and ranges may be incomplete. Confirm company fit and current systems before outreach.','small muted'));
  if(isOwner()&&!account.blocked){
    let fit=input('checkbox'),reason=el('textarea');reason.required=true;reason.maxLength=500;
    left.append(formCard('Review evidence',[add(el('label',null,'check'),fit,document.createTextNode('I confirm company fit, current role, evidence scope and permitted business use.')),field('Review reason',reason)],'Approve selected contacts',async()=>{await api('accounts/'+encodeURIComponent(id)+'/review',{approved:true,contact_ids:checks.filter(x=>x[1].checked).map(x=>x[0]),confirmed_fit_and_business_use:fit.checked,expected_version:account.version,reason:reason.value});toast('Account approved');await openAccount(id)}));
    if(account.approved)left.append(btn('Withdraw approval',async()=>{if(!reason.value.trim())throw Error('Enter a review reason');await api('accounts/'+encodeURIComponent(id)+'/review',{approved:false,expected_version:account.version,reason:reason.value});toast('Approval withdrawn');await openAccount(id)},'danger'));
    let team=(await api('team')).items;if(current!==pageEpoch||revision!==detailEpoch)return;let assigned=choose([['','Unassigned'],...team.filter(x=>x.active).map(x=>[x.subject,x.label])],account.assignee||'');let priority=choose([['1','High'],['2','Normal'],['3','Low']],String(account.priority));
    right.append(formCard('Assignment',[field('Representative',assigned),field('Priority',priority)],'Save assignment',async()=>{await api('accounts/'+encodeURIComponent(id)+'/assign',{subject:assigned.value||null,priority:Number(priority.value),expected_version:account.version});toast('Assignment saved');await openAccount(id)}));
  }
  if(account.approved&&!account.blocked){
    const approved=account.contacts.filter(c=>c.approved);
    let person=choose([['','Choose a contact'],...approved.map(c=>[c.id,c.name+' · '+label(c.channel)])]);let outcome=choose(outcomes,'not_reached');let note=el('textarea');note.maxLength=1500;let due=input('datetime-local');const req=issue();
    left.append(formCard('Record contact activity',[field('Contact',person),field('Outcome',outcome),field('Follow-up / meeting date',due),field('Business notes',note)],'Save activity',async()=>{await api('accounts/'+encodeURIComponent(id)+'/activity',{request_key:req,expected_version:account.version,outcome:outcome.value,contact_id:person.value||null,note:note.value,due_at:due.value?new Date(due.value).toISOString():null});toast('Activity recorded');if(outcome.value==='do_not_contact')await navigate(route,true);else await openAccount(id)}));
    let stageSelect=choose(isOwner()?stages:stages.filter(s=>s!=='won'&&s!=='lost'),account.stage),sr=input('text','Reason for stage change');sr.required=true;
    right.append(formCard('Pipeline stage',[field('Stage',stageSelect),field('Reason',sr)],'Update stage',async()=>{await api('accounts/'+encodeURIComponent(id)+'/stage',{stage:stageSelect.value,expected_version:account.version,reason:sr.value});toast('Pipeline updated');await openAccount(id)}));
    if(approved.length){let cp=choose(approved.map(c=>[c.id,c.name+' · '+label(c.channel)])),cn=el('textarea');cn.required=true;cn.maxLength=1000;let req=issue();right.append(formCard('Report contact correction',[field('Contact',cp),field('What needs review?',cn)],'Send to review',async()=>{await api('accounts/'+encodeURIComponent(id)+'/corrections',{request_key:req,expected_version:account.version,contact_id:cp.value,note:cn.value});toast('Correction recorded for review');await openAccount(id)}))}
  }
  right.append(el('h3','Activity timeline'));const timeline=el('div',null,'history');
  for(let event of account.activity){let time=el('time',formatDate(event.at));time.dateTime=event.at;timeline.append(add(el('div',null,'event'),el('strong',label(event.outcome)),el('p',event.note||'No note'),time))}if(!account.activity.length)timeline.append(el('p','No activity recorded.','muted'));right.append(timeline);
  if(account.tasks.length){right.append(el('h3','Open follow-ups'));for(let t of account.tasks)right.append(add(el('div',null,'split'),el('p',t.label+' · '+formatDate(t.due_at)),btn('Complete',async()=>{await api('tasks/'+encodeURIComponent(t.id)+'/complete',{expected_version:t.version});toast('Task completed');await openAccount(id)})))}
  if(current===pageEpoch&&revision===detailEpoch){detail.scrollIntoView({block:'start',behavior:'auto'});detail.querySelector('button').focus({preventScroll:true})}
}
boot();
