'use strict';
const $=id=>document.getElementById(id);
const el=(tag,txt=null,cls=null)=>{const n=document.createElement(tag);if(txt!==null)n.textContent=String(txt);if(cls)n.className=cls;return n};
const add=(parent,...nodes)=>{parent.append(...nodes);return parent};
const btn=(label,fn,cls='outline')=>{const b=el('button',label,cls);b.type='button';b.addEventListener('click',()=>run(fn));return b};
const link=(label,href,cls)=>{let a=el('a',label,cls);a.href=href;return a};
const label=(s)=>String(s||'').replaceAll('_',' ').replace(/\b[a-z]/g,c=>c.toUpperCase());
const formatDate=v=>{if(!v)return 'Unknown';let d=new Date(v);return Number.isNaN(d.getTime())?String(v):d.toLocaleString('en-IE',{dateStyle:'medium',timeStyle:v.includes('T')?'short':undefined})};
const stages=['new','attempted','conversation','meeting_booked','qualified_meeting','proposal','won','lost'];
const activityOutcomes={
  call:['not_reached','connected','callback','wrong_number','wrong_person','not_interested','do_not_contact','meeting_booked'],
  email:['email_sent','email_replied','email_bounced','wrong_person','not_interested','do_not_contact','callback','meeting_booked'],
  meeting:['meeting_held','meeting_no_show','callback','not_interested','do_not_contact','meeting_booked'],
  other:['task_completed'],note:['note']
};
const outcomes=[...new Set(Object.values(activityOutcomes).flat())];
const activityLabels={call:'Phone call',email:'Email',meeting:'Meeting',other:'Other task',note:'Note',legacy:'Historical activity'};
const reportLabel=v=>activityLabels[v]||label(v);
const validNote=v=>{let t=v.trim();return t.length>=3&&/[\p{L}\p{N}]/u.test(t)&&!['done','n/a','none','called','sent','test','nil','na'].includes(t.toLowerCase().replace(/[.!]+$/,''))};

const routesOwner=[['overview','Overview','◫'],['market','Market','▤'],['people','Decision-makers','◎'],['graph','Knowledge graph','✣'],['studio','Research Studio','⌕'],['review','Review & assign','✓'],['pipeline','Pipeline','▥'],['tasks','Follow-ups','◷'],['activity','Team activity','◷'],['team','Team','◉'],['corrections','Corrections','◇']];
const routesRep=[['overview','Today','◫'],['market','My accounts','▤'],['tasks','Follow-ups','◷'],['pipeline','My pipeline','▥'],['activity','My activity','◷']];
let mode='',employeeAccounts=false,loginChoice='owner',setupToken='',token='',csrf='',session=null,epoch=0,pageEpoch=0,detailEpoch=0,route='overview',filter={q:'',stage:'',offset:0},activityFilter={period:'7d',employee:'',method:'',unread:false,offset:0},toastTimer,working=false;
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
function reset(){if(window.OwnerGraph)window.OwnerGraph.dispose();epoch++;pageEpoch++;token='';csrf='';session=null;$('workspace').hidden=true;$('login').hidden=false;$('screen').replaceChildren();$('detail').replaceChildren();$('detail').hidden=true;$('navigation').replaceChildren();$('identity-detail').textContent='';$('login-password').value='';$('employee-password').value='';$('setup-password').value='';$('setup-confirm').value='';$('access-token').value='';$('toast').hidden=true;if(employeeAccounts&&!setupToken)authenticationChoice(loginChoice==='setup'?'employee':loginChoice);status('Not connected')}
async function enter(){
  if(mode!=='legacy_bearer'){const r=await request('/auth/session',undefined,true);csrf=r.csrf}
  session=await api('session');if(session.subject.startsWith('employee:'))loginChoice='employee';$('login').hidden=true;$('workspace').hidden=false;$('identity-role').textContent=session.role==='owner'?'Owner':session.role==='sales_rep'?'Sales representative':'Access not assigned';$('identity-detail').textContent=session.subject.startsWith('employee:')?'Employee account':session.subject.replace(/^komova:/,'');
  filter={q:'',stage:'',offset:0};activityFilter={period:'7d',employee:'',method:'',unread:false,offset:0};route='overview';renderNavigation();await navigate('overview')
}
function authenticationChoice(choice){
  loginChoice=choice;$('auth-choice').hidden=!employeeAccounts||choice==='setup';
  $('auth-komova').hidden=mode!=='komova_session'||choice!=='owner';
  $('auth-employee').hidden=!employeeAccounts||choice!=='employee';
  $('auth-setup').hidden=!employeeAccounts||choice!=='setup';
  $('choose-owner').setAttribute('aria-pressed',String(choice==='owner'));
  $('choose-employee').setAttribute('aria-pressed',String(choice==='employee'));
  $('login-password').value='';$('employee-password').value='';$('setup-password').value='';$('setup-confirm').value='';
}
async function boot(){
  // Invitation secret is fragment-only; remove it from browser history before any request.
  const f=new URLSearchParams(location.hash.slice(1));setupToken=f.get('employee-setup')||'';
  if(setupToken)history.replaceState(null,'',location.pathname+location.search);
  try{const r=await fetch('/auth/mode',{cache:'no-store'});if(!r.ok)throw Error('Sign-in unavailable');const info=await r.json();mode=info.mode;employeeAccounts=Boolean(info.employee_accounts);
    // Do not expose editable sign-in forms until the initial session check is
    // finished: a late unauthenticated response must not erase a new password.
    let connected=false;if(!setupToken&&mode!=='legacy_bearer'){try{await enter();connected=true}catch{reset()}}
    $('auth-oidc').hidden=mode!=='oidc_session';$('auth-bearer').hidden=mode!=='legacy_bearer';
    authenticationChoice(setupToken&&employeeAccounts?'setup':connected?loginChoice:'owner');
    if(!connected)status(setupToken&&employeeAccounts?'Set your password to activate your employee account.':'Not connected');
  }catch{status('Authentication unavailable. Please try again later.',true)}
}
$('choose-owner').addEventListener('click',()=>{authenticationChoice('owner');status('Not connected')});
$('choose-employee').addEventListener('click',()=>{authenticationChoice('employee');status('Not connected')});
$('cancel-setup').addEventListener('click',()=>{setupToken='';authenticationChoice('employee');status('Not connected')});
$('auth-komova').addEventListener('submit',e=>{e.preventDefault();run(async()=>{let password=$('login-password').value;$('login-password').value='';status('Signing in…');const r=await fetch('/auth/komova/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:$('login-email').value,password}),credentials:'same-origin',cache:'no-store'});password='';if(!r.ok)throw Error('Sign-in failed. Check your account and try again.');await enter()})});
$('auth-employee').addEventListener('submit',e=>{e.preventDefault();run(async()=>{let password=$('employee-password').value;$('employee-password').value='';status('Signing in…');await request('/auth/employee/login',{email:$('employee-email').value,password},true);password='';await enter()})});
$('auth-setup').addEventListener('submit',e=>{e.preventDefault();run(async()=>{let password=$('setup-password').value;if(password!==$('setup-confirm').value)throw Error('Passwords do not match');$('setup-password').value='';$('setup-confirm').value='';status('Setting password…');let result=await request('/auth/employee/setup',{invite:setupToken,password},true);password='';setupToken='';authenticationChoice('employee');$('employee-email').value=result.email;status('Password set. You can now sign in.');$('employee-password').focus()})});
$('auth-bearer').addEventListener('submit',e=>{e.preventDefault();run(async()=>{token=$('access-token').value;$('access-token').value='';await enter()})});
$('logout').addEventListener('click',()=>run(async()=>{if(mode!=='legacy_bearer')await request('/auth/logout',{});reset();authenticationChoice(loginChoice==='setup'?'employee':loginChoice)}));
$('mobile-nav').addEventListener('click',()=>{let open=$('navigation').classList.toggle('open');$('mobile-nav').setAttribute('aria-expanded',String(open))});
function renderNavigation(){
  const nav=$('navigation');nav.replaceChildren();let items=session.role==='owner'?routesOwner:session.role==='sales_rep'?routesRep:[];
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
  if(window.OwnerGraph)window.OwnerGraph.dispose();
  if(['graph','studio'].includes(next)&&!isOwner())next='overview';
  let current=++pageEpoch;route=next;if(!keep)filter={q:'',stage:'',offset:0};closeDetail();renderNavigation();$('navigation').classList.remove('open');$('mobile-nav').setAttribute('aria-expanded','false');
  $('breadcrumb').textContent=(isOwner()?routesOwner:routesRep).find(x=>x[0]===next)?.[1]||'Workspace';
  $('screen').replaceChildren(el('p','Loading…','muted'));
  if(session.role==='research'){
    if(current!==pageEpoch)return;
    $('screen').replaceChildren(head('Access not assigned','Ask the workspace owner to enable your sales access.'));return;
  }
  if(next==='corrections'){
    if(current!==pageEpoch)return;
    $('screen').replaceChildren(head('Contact corrections','Review representative feedback and keep account evidence accurate.'));
    if(isOwner()&&session.enabled){
      let corrections=await api('corrections');if(current!==pageEpoch)return;
      if(!corrections.items.length)$('screen').append(empty('No outstanding corrections','Representative feedback will appear here for review.'));
      for(const row of corrections.items){
        let reason=el('textarea');reason.required=true;let decision=choose([['keep_for_research','Retain for research'],['block_contact','Block contact'],['dismiss','Dismiss']]);
        let card=formCard(row.company,[el('p',row.note),el('p',formatDate(row.at),'small muted'),btn('Open account',()=>openAccount(row.account_id)),field('Decision',decision),field('Review reason',reason)],'Resolve correction',async()=>{await api('corrections/'+encodeURIComponent(row.id)+'/review',{decision:decision.value,reason:reason.value});toast('Correction reviewed');await navigate('corrections')});$('screen').append(card)
      }
    }else $('screen').append(empty('Awaiting configuration','No private sales projection is enabled.'));return;
  }
  if(!session.enabled){$('screen').replaceChildren(head('Sales workspace','Your private sales data has not been enabled.'),empty('Awaiting configuration','An approved sales projection and private graph import must be configured before accounts are available.'));return}
  let nodes=[];
  if(next==='graph'){
    if(!isOwner())return;
    const root=el('section',null,'kg-root');
    $('screen').replaceChildren(head('Knowledge graph','Explore documented relationships across your market.'),root);
    window.OwnerGraph.mount(root,{api,openAccount,live:()=>current===pageEpoch&&isOwner(),toast});return;
  }else if(next==='studio'){
    await studioView(current);return;
  }else if(next==='activity'){
    nodes=await activityView(current);
  }else if(next==='overview'||next==='performance'||next==='pipeline'){
    const data=await api('overview');if(current!==pageEpoch)return;
    const title=next==='pipeline'?'Sales pipeline':next==='performance'?'My performance':isOwner()?'Sales overview':'Today';
    const desc=next==='pipeline'?'Track commercial progress from initial outreach to customer.':next==='performance'?'Actual recorded activity and outcomes.':isOwner()?'Review your market, assignments and sales progress.':'Your assigned accounts and due follow-ups.';
    nodes.push(head(title,desc,btn(isOwner()?'Review accounts':'Open my accounts',()=>navigate(isOwner()?'review':'market'),'primary')));
    let grid=el('div',null,'metric-grid');
    if(next==='performance')add(grid,metric('Connected',data.outcomes.connected||0),metric('Meetings booked',data.outcomes.meeting_booked||0),metric('Follow-ups due',data.due_tasks),metric('Assigned accounts',data.assigned));
    else add(grid,metric('Accounts',data.accounts),metric(isOwner()?'Awaiting review':'Assigned',isOwner()?data.pending_review:data.assigned),metric('Follow-ups due',data.due_tasks),metric('Meetings booked',data.outcomes.meeting_booked||0));
    nodes.push(grid);
    let aside=add(el('section',null,'panel'),el('h2',isOwner()?'Contact activity':'Next actions'));
    if(isOwner()){aside.append(btn('Team activity · '+(data.unread_activity||0)+' unread',()=>navigate('activity'),'primary'));for(const o of outcomes.filter(o=>data.outcomes[o])){aside.append(add(el('div',null,'split'),el('p',label(o),'small muted'),el('strong',data.outcomes[o]||0)))}aside.append(el('hr'));aside.append(el('p',data.import?'Graph version '+data.import.version+' · '+formatDate(data.import.imported_at):'No approved market snapshot imported.','small muted'))}
    else{aside.append(el('p',data.due_tasks+' follow-ups due'));aside.append(add(el('div',null,'row'),btn('View follow-ups',()=>navigate('tasks'),'primary'),btn('My activity',()=>navigate('activity'))))}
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
    nodes.push(head('Team','Create employee accounts, manage access and assign sales work.'));
    let d=await api('team');if(current!==pageEpoch)return;
    if(d.employee_accounts){
      let name=input('text','Full name'),email=input('email','employee@company.com');name.required=email.required=true;name.maxLength=120;email.maxLength=254;
      nodes.push(formCard('Create employee',[field('Employee name',name),field('Work email',email),el('p','Sales-only access. The employee chooses their own password using a one-time link valid for 48 hours.','small muted')],'Create employee',async()=>{let result=await api('team/employees',{name:name.value,email:email.value});await navigate('team');showInvitation(result)}));
    }
    let subject=input('text','Existing identity subject'),name=input('text','Display name');subject.required=name.required=true;
    const existing=formCard('Enable representative',[field('Existing identity subject',subject),field('Display name',name),el('p','For an existing identity-provider account only.','small muted')],'Enable sales access',async()=>{await api('team',{subject:subject.value,label:name.value,active:true,expected_version:0});toast('Representative enabled');await navigate('team')});
    if(d.employee_accounts){let advanced=el('details',null,'feedback-details');advanced.append(el('summary','Link an existing account'),existing);nodes.push(advanced)}else nodes.push(existing);
    nodes.push(d.items.length?table(['Representative','Work email / identity','Access',''],d.items.map(r=>{
      const state=!r.active?'Revoked':r.local_account&&!r.password_set?r.invite_expires&&Date.parse(r.invite_expires)>Date.now()?'Invited':'Setup required':'Active';
      let actions=add(el('div',null,'row'),btn(r.active?'Revoke':'Re-enable',async()=>{await api('team',{subject:r.subject,label:r.label,active:!r.active,expected_version:r.version});toast('Access updated');await navigate('team')},r.active?'danger':'outline'));
      if(r.local_account&&r.active)actions.append(btn(r.password_set?'Reset password':'New setup link',async()=>{if(!window.confirm('Issue a new setup link? Any previous invitation or password and active sessions will be invalidated.'))return;let result=await api('team/employees/'+encodeURIComponent(r.subject)+'/reset',{expected_version:r.version});await navigate('team');showInvitation(result)}));
      return [r.label,r.email||r.subject,tag(state,state==='Active'?'good':state==='Revoked'?'bad':'warn'),actions]
    })):empty('No employees enrolled','Create an employee account to assign sales work.'));
  }
  if(current===pageEpoch)$('screen').replaceChildren(...nodes);
}
function showInvitation(result){
  if(route!=='team'||!isOwner())return;
  const url=location.origin+'/#employee-setup='+encodeURIComponent(result.invite),value=input('text','',url);value.readOnly=true;
  const card=add(el('section',null,'panel invitation-panel'),el('h2','Employee setup link'),el('p','Share privately with '+result.email+'. It expires '+formatDate(result.expires_at)+' and can be used only once. The link is not emailed automatically.','muted'),field('One-time setup link',value),add(el('div',null,'row'),btn('Copy setup link',async()=>{await navigator.clipboard.writeText(url);toast('Setup link copied')},'primary'),btn('Dismiss',()=>card.remove())));
  $('screen').insertBefore(card,$('screen').children[1]||null);card.scrollIntoView({block:'start'});value.focus();value.select();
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
  return table(['Account','Task','Due',''],items.map(r=>[r.company,r.label,formatDate(r.due_at),add(el('div',null,'row'),btn('Open',()=>openAccount(r.account_id)),btn('Complete',()=>openAccount(r.account_id,r.id),'primary'))]))}
function valueString(v){if(typeof v==='string'||typeof v==='number')return String(v);if(Array.isArray(v))return v.join(' – ');if(v&&typeof v==='object'){if(v.summary)return String(v.summary);if(v.lower!==undefined)return v.lower+' – '+(v.upper??'Unknown');return Object.entries(v).map(([k,x])=>label(k)+': '+String(x)).join(' · ')}return 'Unknown'}
function formatRange(v){return Array.isArray(v)?String(v[0])+' – '+(v[1]??'Unknown'):'Unknown'}
async function openAccount(id,taskId=null){
  const current=pageEpoch,revision=++detailEpoch,account=await api('accounts/'+encodeURIComponent(id));if(current!==pageEpoch||revision!==detailEpoch)return;
  const detail=$('detail');detail.hidden=false;detail.replaceChildren();
  add(detail,add(el('div',null,'detail-head'),add(el('div'),el('h2',account.label),el('p',account.sector||'Industry not established','muted'),tag(account.blocked?'Blocked':account.approved?'Approved for sales':'Pending review',account.blocked?'bad':account.approved?'good':'warn')),btn('Close',closeDetail)));
  let left=el('section',null,'detail-section'),right=el('section',null,'detail-section');add(detail,add(el('div',null,'detail-grid'),left,right));
  left.append(el('h3','Business contacts'));
  let checks=[],draft=null;
  for(const c of account.contacts){let box=el('article',null,'contact-card');
    add(box,add(el('div',null,'name'),el('strong',c.name),tag(label(c.channel),c.channel==='mobile'?'good':' ')),el('p',c.title,'muted small'));
    let val=el('p',c.value,'channel');
    if(c.approved&&!account.blocked){let contactLink=link(c.value,(c.channel==='email'?'mailto:':'tel:')+c.value);contactLink.addEventListener('click',()=>{if(draft)draft.prepare(c,false)});val.replaceChildren(contactLink)}
    box.append(val);box.append(el('p',c.approved?'Approved business contact · reachability unverified':'Pending review · not outreach-ready','small muted'));
    box.append(add(el('div',null,'evidence'),source(c.evidence.contact.source,'Contact evidence'),source(c.evidence.role.source,'Role evidence'),el('span','Review by '+c.expires_on,'muted')));
    if(c.evidence.contact.caveat)box.append(el('p',c.evidence.contact.caveat,'small muted'));
    if(c.approved&&account.approved&&!account.blocked)box.append(btn(c.channel==='email'?'Log email':'Log call',()=>{if(draft)draft.prepare(c,true);else toast('Loading activity form…')},'outline'));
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
    const selectedTask=taskId?account.tasks.find(t=>t.id===taskId):null;
    if(taskId&&!selectedTask)toast('Follow-up is no longer open',true);
    draft=outreachForm(account,selectedTask,async outcome=>{if(outcome==='do_not_contact')await navigate(route,true);else await openAccount(id)});
    if(selectedTask)left.prepend(draft.root);else left.append(draft.root);
    let stageSelect=choose(isOwner()?stages:stages.filter(s=>s!=='won'&&s!=='lost'),account.stage),sr=input('text','Reason for stage change');sr.required=true;
    right.append(formCard('Pipeline stage',[field('Stage',stageSelect),field('Reason',sr)],'Update stage',async()=>{await api('accounts/'+encodeURIComponent(id)+'/stage',{stage:stageSelect.value,expected_version:account.version,reason:sr.value});toast('Pipeline updated');await openAccount(id)}));
    if(approved.length){let cp=choose(approved.map(c=>[c.id,c.name+' · '+label(c.channel)])),cn=el('textarea');cn.required=true;cn.maxLength=1000;let req=issue();right.append(formCard('Report contact correction',[field('Contact',cp),field('What needs review?',cn)],'Send to review',async()=>{await api('accounts/'+encodeURIComponent(id)+'/corrections',{request_key:req,expected_version:account.version,contact_id:cp.value,note:cn.value});toast('Correction recorded for review');await openAccount(id)}))}
  }
  right.append(el('h3','Activity timeline'));const timeline=el('div',null,'history');
  for(let event of account.activity){let time=el('time',formatDate(event.at));time.dateTime=event.at;let item=add(el('div',null,'event'),el('strong',(event.method?reportLabel(event.method)+' · ':'')+label(event.outcome)),el('p',event.note||'Historical record · no note'),el('p',(isOwner()?event.employee+' · ':'')+(event.contact_name||''),'small muted'),time);for(const fb of event.feedback||[])item.append(feedbackLine(fb));timeline.append(item)}if(!account.activity.length)timeline.append(el('p','No activity recorded.','muted'));right.append(timeline);
  if(account.tasks.length){right.append(el('h3','Open follow-ups'));for(let t of account.tasks)right.append(add(el('div',null,'split'),el('p',t.label+' · '+formatDate(t.due_at)),btn('Complete',()=>openAccount(id,t.id))))}
  if(current===pageEpoch&&revision===detailEpoch){detail.scrollIntoView({block:'start',behavior:'auto'});if(taskId&&draft){draft.root.scrollIntoView({block:'start',behavior:'auto'});draft.focus()}else detail.querySelector('button').focus({preventScroll:true})}
}
function outreachForm(account,task,onSaved){
  const approved=account.contacts.filter(c=>c.approved);
  let choices=['call','email','meeting',...(task?['other']:['note'])];
  let defaultMethod=approved.some(c=>c.channel==='mobile'||c.channel==='office')?'call':approved.some(c=>c.channel==='email')?'email':task?'other':'note';
  let method=choose(choices.map(k=>[k,activityLabels[k]]),defaultMethod),person=choose([]),outcome=choose([]),
      note=el('textarea'),due=input('datetime-local'),submit=el('button',task?'Complete follow-up':'Mark outreach as done','primary'),req=issue();
  note.required=true;note.minLength=3;note.maxLength=1500;note.placeholder='Example: Spoke with finance; asked for a callback on Tuesday.';
  submit.type='submit';method.required=outcome.required=true;
  const form=el('form'),title=task?'Complete '+task.label.toLowerCase():'Record outreach';
  const root=add(el('div',null,'form-card outreach-form'),el('h3',title),
    el('p',task?'Record what happened and complete this follow-up in one step.':'Log calls and emails after you have actually made or sent them. No message is sent from this form.','small muted'),form);
  if(task)root.insertBefore(el('p','Due '+formatDate(task.due_at),'small muted'),form);
  const contactField=field('Contact',person),dueField=field('Follow-up / meeting date',due);
  add(form,field('Activity type',method),contactField,field('Outcome',outcome),dueField,field('Business notes (required)',note),submit);
  function options(select,values,current){
    select.replaceChildren();for(const [v,t] of values){let o=el('option',t);o.value=v;select.append(o)}
    if(values.some(([v])=>v===current))select.value=current;
  }
  function sync(){
    const requiresPerson=['call','email'].includes(method.value);
    person.required=requiresPerson;due.required=['callback','meeting_booked'].includes(outcome.value);
    const suppress=['do_not_contact','not_interested','email_bounced','wrong_number','wrong_person'].includes(outcome.value);
    dueField.hidden=suppress;if(suppress)due.value='';
    submit.textContent=task?'Complete follow-up':method.value==='note'?'Save note':'Mark outreach as done';
    submit.disabled=working||!validNote(note.value)||(requiresPerson&&!person.value)||!outcome.value||(due.required&&!due.value);
  }
  function configure(selected=''){
    let eligible=approved.filter(c=>method.value==='email'?c.channel==='email':method.value==='call'?c.channel!=='email':true);
    let initial=selected||((eligible.length===1&&['call','email'].includes(method.value))?eligible[0].id:'');
    options(person,[['', ['call','email'].includes(method.value)?'Choose a contact':'No named contact'],...eligible.map(c=>[c.id,c.name+' · '+label(c.channel)])],initial);
    options(outcome,activityOutcomes[method.value].map(k=>[k,label(k)]),'');
    sync();
  }
  method.addEventListener('change',()=>configure());for(const control of [person,outcome,note,due]){control.addEventListener('input',sync);control.addEventListener('change',sync)}
  form.addEventListener('submit',e=>{e.preventDefault();sync();if(submit.disabled)return;working=true;sync();run(async()=>{
      const payload={request_key:req,expected_version:account.version,method:method.value,outcome:outcome.value,contact_id:person.value||null,note:note.value,due_at:due.value?new Date(due.value).toISOString():null};
      if(task){payload.expected_task_version=task.version;await api('tasks/'+encodeURIComponent(task.id)+'/complete',payload)}
      else await api('accounts/'+encodeURIComponent(account.id)+'/activity',payload);
      toast(task?'Follow-up completed':method.value==='note'?'Note saved':'Outreach completed');await onSaved(outcome.value)
    }).finally(()=>{working=false;sync()})});
  configure();
  return {root,focus:()=>method.focus({preventScroll:true}),prepare:(c,focus)=>{method.value=c.channel==='email'?'email':'call';configure(c.id);if(focus){root.scrollIntoView({block:'start',behavior:'auto'});outcome.focus({preventScroll:true})}}};
}
function feedbackLine(fb){return add(el('div',null,'feedback-line'),el('strong','Owner feedback'),el('p',fb.note),el('time',formatDate(fb.at),'small muted'))}
async function activityView(current){
  let own=isOwner(),team=own?(await api('team')).items:[];if(current!==pageEpoch)return [];
  let query=new URLSearchParams({period:activityFilter.period,method:activityFilter.method,offset:String(activityFilter.offset)});
  if(own){query.set('employee',activityFilter.employee);query.set('unread',String(activityFilter.unread))}
  let data=await api('activity?'+query);if(current!==pageEpoch)return [];
  let nodes=[head(own?'Team activity':'My activity',own?'Review completed outreach, follow-ups and employee feedback. Activities are manually reported.':'Review your completed outreach, follow-ups and owner feedback.',btn('Refresh activity',()=>navigate('activity',true)))];
  let period=choose([['24h','Last 24 hours'],['7d','Last 7 days'],['30d','Last 30 days']],activityFilter.period);
  let employee=choose([['','All employees'],...team.map(r=>[r.subject,r.label+(r.active?'':' (revoked)')])],activityFilter.employee);
  let method=choose([['','All activity types'],...Object.entries(activityLabels)],activityFilter.method);
  let unread=input('checkbox');unread.checked=activityFilter.unread;
  let toolbar=el('form',null,'toolbar'),apply=el('button','Apply filters','primary');apply.type='submit';
  add(toolbar,field('Period',period));if(own)toolbar.append(field('Employee',employee));add(toolbar,field('Activity type',method));if(own)toolbar.append(add(el('label',null,'check filter-check'),unread,document.createTextNode('Unread only')));toolbar.append(apply);
  toolbar.addEventListener('submit',e=>{e.preventDefault();activityFilter={period:period.value,employee:own?employee.value:'',method:method.value,unread:own&&unread.checked,offset:0};run(()=>navigate('activity',true))});nodes.push(toolbar);
  let m=data.metrics,g=el('div',null,'metric-grid');
  add(g,metric('Calls logged',m.calls),metric('Emails logged',m.emails),metric('Meetings booked',m.meetings_booked),metric(own?'Unread activity':'Overdue follow-ups',own?data.unread:m.overdue));
  nodes.push(g);
  if(own)nodes.push(el('h2','Employee performance'),data.employees.length?table(['Employee','Calls','Emails','Booked','Qualified','Overdue','Untouched'],data.employees.map(r=>[r.name,r.calls,r.emails,r.meetings_booked,r.qualified_meetings,r.overdue,r.untouched])):empty('No employees yet','Enable a representative in Team to start tracking outreach.'));
  else nodes.push(add(el('div',null,'metric-grid'),metric('Meetings held',m.meetings),metric('Qualified meetings',m.qualified_meetings),metric('Untouched accounts',m.untouched)));
  nodes.push(el('h2','Activity history'),el('p','Counts reflect logged activity, not independently verified delivery or call records.','small muted'));
  if(!data.items.length)nodes.push(empty('No activity in this view','Completed outreach will appear here. Change the filters to see other records.'));
  for(const event of data.items){
    let card=el('article',null,'activity-card'),heading=add(el('div',null,'activity-card-head'),add(el('div'),el('h3',event.company),el('p',(own?event.employee+' · ':'')+reportLabel(event.method)+' · '+formatDate(event.at),'small muted')),add(el('div',null,'row'),tag(event.status==='done'?'Done':'Recorded',event.status==='done'?'good':''),...(own&&event.unread?[tag('Unread','warn')]:[])));
    card.append(heading);if(event.contact_name)card.append(el('p',event.contact_name,'small muted'));
    card.append(add(el('div',null,'activity-outcome'),el('strong',label(event.outcome)),el('p',event.note||'Historical record · no note')));
    if(event.task_id)card.append(el('p','Follow-up completed with this activity.','small muted'));
    for(const fb of event.feedback)card.append(feedbackLine(fb));
    let actions=el('div',null,'row');if(event.can_open)actions.append(btn('Open account',()=>openAccount(event.account_id)));
    if(own&&event.unread)actions.append(btn('Mark read',async()=>{await api('activity/'+encodeURIComponent(event.id)+'/read',{});toast('Marked read');await navigate('activity',true)}));
    card.append(actions);
    if(own){let details=el('details',null,'feedback-details');details.append(el('summary','Leave feedback'));let note=el('textarea');note.required=true;note.minLength=3;note.maxLength=1500;note.placeholder='Add feedback or a next-action suggestion for the employee.';
      let req=issue();details.append(formCard('Owner feedback',[field('Feedback (required)',note)],'Send feedback',async()=>{if(!validNote(note.value))throw Error('Enter a meaningful feedback note');await api('activity/'+encodeURIComponent(event.id)+'/feedback',{request_key:req,note:note.value});toast('Feedback saved');await navigate('activity',true)}));card.append(details)}
    nodes.push(card);
  }
  let pager=el('div',null,'pagination');if(activityFilter.offset)pager.append(btn('Previous',()=>{activityFilter.offset=Math.max(0,activityFilter.offset-30);return navigate('activity',true)}));pager.append(el('span',data.items.length?'Showing '+(activityFilter.offset+1)+'–'+(activityFilter.offset+data.items.length):'No results'));if(data.next!==null)pager.append(btn('Next',()=>{activityFilter.offset=data.next;return navigate('activity',true)}));nodes.push(pager);
  return nodes;
}
boot();

async function studioView(current){
  const [config,history]=await Promise.all([api('studio/config'),api('studio/runs')]);
  if(current!==pageEpoch||!isOwner())return;
  const screen=$('screen'),root=el('section',null,'studio-layout');
  screen.replaceChildren(head('Research Studio','Research public company evidence, assess existing companies and compare models.'),root);
  const recent=el('section',null,'studio-history');
  const model=choose([...config.providers.map(p=>[p.id,p.label+' · '+p.model]),...(config.auto_available?[['auto','Automatic · benchmark-qualified']]:[])],config.providers[0]?.id||''),sector=choose([['manufacturing','Manufacturing'],['wholesale','Wholesale'],['distribution','Distribution']],'manufacturing'),objective=choose([['qualification','Company qualification'],['evidence_gaps','Evidence gaps']],'qualification');
  const mode=choose([['research','Assess existing companies'],['web','Discover and enrich company evidence'],...(config.adaptive_enabled?[['adaptive_web','Adaptive company research']]:[]),['benchmark','Synthetic model benchmark']],config.web_enabled?'web':'research');
  const limit=el('input');limit.type='number';limit.min='1';limit.max=String(config.max_companies);limit.value='5';limit.required=true;
  const note=el('p','','muted');note.setAttribute('role','status');
  const submit=el('button','Run assessment','primary');submit.type='submit';
  const form=el('form',null,'studio-form'),scope=el('div',null,'studio-fields');
  const modelField=field('Model',model),objectiveField=field('Objective',objective),explanation=el('p','','small muted');
  add(scope,field('Industry',sector),objectiveField,field('Company limit',limit));
  add(form,field('Mode',mode),modelField,scope,explanation,submit,note);
  if(Object.keys(config.method_yields||{}).length){
    const learning=el('details');learning.append(el('summary','Reviewed source performance'));
    for(const [method,counts] of Object.entries(config.method_yields))learning.append(el('p',label(method)+': '+counts.approved+' accepted · '+counts.rejected+' rejected','small muted'));
    form.append(learning);
  }
  let busy=false,pending=null;
  function refreshMode(){
    const isAdaptive=mode.value==='adaptive_web',isWeb=mode.value==='web'||isAdaptive;
    scope.hidden=mode.value==='benchmark';modelField.hidden=isWeb&&!isAdaptive;objectiveField.hidden=isWeb;
    limit.max=String(isWeb?config.web_max_companies:config.max_companies);
    if(Number(limit.value)>Number(limit.max))limit.value=limit.max;
    if((mode.value==='benchmark'||isAdaptive)&&model.value==='auto')model.value=config.providers[0]?.id||'';
    const autoOption=Array.from(model.options).find(o=>o.value==='auto');if(autoOption)autoOption.disabled=mode.value==='benchmark'||isAdaptive;
    submit.disabled=busy||(isWeb?!config.web_enabled:!config.providers.length)||(isAdaptive&&!(config.adaptive_providers||[]).includes(model.value));
    submit.textContent=isAdaptive?'Run adaptive research':isWeb?'Research public websites':mode.value==='benchmark'?'Run benchmark':'Run assessment';
    explanation.textContent=isAdaptive?'Model selects numbered approved company research actions. Maximum three model calls within the configured per-run cost limit, existing web limits and owner review. No raw pages or contact data sent.':isWeb?'Reads current graph-linked company websites and approved directories. At most '+config.web_max_fetches+' requests; only typed business evidence is retained. Review before enrichment. No model cost.':'One explicit model call. Only numeric company evidence and opaque IDs are sent. Maximum '+config.daily_limit+' Studio runs per 24 hours.';
    note.textContent=isAdaptive&&!(config.adaptive_providers||[]).includes(model.value)?'Select an explicitly priced provider.':isWeb?(config.web_enabled?'Public source approval active.':'Public web research is disabled until a source approval is configured.'):(config.providers.length?'':'No model configured. Ask the deployment owner to configure a provider.');
  }
  mode.addEventListener('change',refreshMode);model.addEventListener('change',refreshMode);refreshMode();
  function safeLink(url,labelText){
    try{const u=new URL(url);if(u.protocol!=='https:'||u.username||u.password)return el('span','Source unavailable');const a=el('a',labelText);a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';return a}catch{return el('span','Source unavailable')}
  }
  function show(items){
    recent.replaceChildren(el('h2','Recent runs'));
    if(!items.length)recent.append(el('p','No runs yet.','muted'));
    for(const r of items){
      const card=el('details',null,'studio-run');card.append(el('summary',label(r.mode)+' · '+label(r.state)+' · '+formatDate(r.created)));
      card.append(el('p',r.provider+' · '+label(r.sector)+(r.graph_version?' · Graph v'+r.graph_version:'')+' · '+label(r.objective),'small muted'));
      if(r.result.reason)card.append(el('p',r.result.reason));
      if(r.state==='empty')card.append(el('p','No eligible company evidence for this sector.'));
      if(r.result.decisions){
        card.append(el('p',r.result.agreement+'/'+r.result.total+' agreement with deterministic qualification rules · '+r.result.elapsed_ms+' ms. Not independent accuracy.'));
        if(r.result.selected_provider)card.append(el('p','Selected model: '+r.result.selected_provider+' · '+r.result.model,'small muted'));
        if(r.mode==='benchmark'&&r.result.action_agreement!==undefined)card.append(el('p','Research-action agreement: '+r.result.action_agreement+'/'+r.result.total+' · Estimated cost: '+(r.result.estimated_cost==null?'Unknown':'$'+r.result.estimated_cost.toFixed(6))+' · Tokens: '+(r.result.usage? r.result.usage.prompt_tokens+r.result.usage.completion_tokens:'Unknown'),'small muted'));
        for(const d of r.result.decisions){
          const item=el('div',null,'studio-decision');
          item.append(el('strong',d.company||d.candidate),el('p','Model: '+label(d.fit)+' · Rule: '+label(d.rule_fit)+' · Next: '+label(d.next_action)));
          const e=d.evidence;item.append(el('p','Staff: '+(e.employees_low??'Unknown')+' – '+(e.employees_high??'Unknown')+' · Revenue (€): '+(e.revenue_low??'Unknown')+' – '+(e.revenue_high??'Unknown'),'small muted'));
          card.append(item);
        }
      }
      if((r.mode==='web'||r.mode==='adaptive_web')&&r.state==='completed'){
        if(r.result.adaptive){const a=r.result.adaptive;card.append(el('p',a.model+' · '+a.attempts.length+' model attempts · Reserved estimate $'+a.reserved_cost.toFixed(4)+' · Measured estimate '+(a.estimated_cost===null?'Unknown':'$'+a.estimated_cost.toFixed(4)),'small muted'));}
        card.append(el('p',(r.result.pages||0)+' retrieved pages · '+(r.result.fetches||0)+' network attempts'+(r.result.pdf_attempts?' · '+r.result.pdf_extracted+'/'+r.result.pdf_attempts+' PDFs processed':''),'small muted'));
        for(const company of r.result.companies||[]){
          const item=el('div',null,'studio-decision');item.append(el('strong',company.company),el('p',label(company.state)+(company.next_action?' · '+label(company.next_action):''),'small muted'));
          const ctx=company.graph_context;
          if(ctx){const details=el('details');details.append(el('summary','Existing graph evidence'));
            details.append(el('p','Numeric target fit: '+label(ctx.numeric_fit)+' (not buying intent)','small muted'));
            details.append(el('p',ctx.observed_role_people+' observed role identities · '+ctx.pending_role_people+' pending · '+ctx.conflicting_role_people+' conflicting · '+ctx.historical_role_people+' historical','small muted'));
            const ch=ctx.eligible_direct_people_by_channel;details.append(el('p','Eligible existing direct channels: '+ch.mobile+' mobile · '+ch.email+' email · '+ch.office+' office (distinct people per type)','small muted'));
            if(ctx.contact_evidence_coverage){
              const contacts=el('details');contacts.append(el('summary','Contact evidence freshness'));
              for(const [kind,v] of Object.entries(ctx.contact_evidence_coverage)){
                contacts.append(el('p',label(kind)+': '+v.current_projected+' current projected · '+v.review_required+' needs review · '+v.stale+' stale · '+v.historical+' historical · '+v.unresolved+' unresolved','small muted'));
              }
              contacts.append(el('p','Distinct people per category; categories may overlap. Mailbox status is not inferred. Separate authorised Reacher history is reviewed privately using the portable Studio command.','small muted'));
              details.append(contacts);
            }
            details.append(el('p',ctx.existing_company_relationship_claims+' company relationship claims · Company fallbacks: '+(ctx.company_fallback_types.map(label).join(', ')||'None recorded'),'small muted'));
            if(ctx.professional_evidence_action)details.append(el('p',label(ctx.professional_evidence_action)+' · Existing evidence only; no new contact collection.','small muted'));
            if(ctx.account_review_available)details.append(btn('Review existing account evidence',()=>openAccount(company.company_id).catch(e=>toast(e.message,true))));
            item.append(details);
          }
          if(company.adaptive_deferred)item.append(el('p','Further linked-page research deferred by model selection, budget or unavailable response.','small muted'));
          if(company.unresolved_relationships)item.append(el('p',company.unresolved_relationships+' unresolved company relationship observations (not retained)','small muted'));
          for(const fact of company.facts){
            const entry=el('div',null,'studio-fact');
            entry.append(el('p',(fact.field==='company_relationship'?label(fact.relationship)+' · '+fact.counterparty_name+(fact.existing_relationship?' (existing link)':' (proposed link)'):fact.field==='erp_product'?'Technology: '+fact.value:(fact.field==='employees'?'Employees':'Annual revenue (€)')+': '+fact.low+' – '+fact.high)+' · '+label(fact.review)),el('p',label(fact.method)+(fact.page?' · '+fact.page:'')+(fact.historical_context?' · Dated publication '+fact.published+' (context only)':'')+(fact.conflict?' · Conflicting observations':'')+(fact.differs_from_graph?' · Differs from imported evidence':'')+' · Measurement period unknown','small muted'),safeLink(fact.source,'Review public source'));
            if(fact.reviewable){
              const actions=el('div',null,'studio-review-actions');
              for(const [decision,caption] of [['approved','Accept as supplemental evidence'],['rejected','Reject']]){
                const button=btn(caption,async()=>{
                  button.disabled=true;
                  try{await api('studio/review',{run_id:r.id,fact_id:fact.id,decision,expected_revision:fact.revision});if(current===pageEpoch){const updated=await api('studio/runs');show(updated.items);recent.querySelector('details').open=true;}}
                  catch(e){toast(e.message,true);button.disabled=false;}
                });button.disabled=fact.review===decision;actions.append(button);
              }entry.append(actions);
            }else entry.append(el('p','Graph changed; rerun before reviewing.','small muted'));
            item.append(entry);
          }
          if(company.missing_evidence?.length)item.append(el('p','Still missing: '+company.missing_evidence.map(label).join(', '),'small muted'));
          if(company.sources?.length){const attempts=el('details');attempts.append(el('summary','Source attempts ('+company.sources.length+')'));for(const a of company.sources){const line=el('p',label(a.kind)+' · '+label(a.state)+' · ');line.append(safeLink(a.source,'Source'));attempts.append(line)}item.append(attempts)}
          card.append(item);
        }
        const candidates=r.result.discovery_candidates||[];
        if(candidates.length){const d=el('details');d.append(el('summary','Unresolved directory companies ('+candidates.length+')'));
          for(const candidate of candidates){const p=el('p',candidate.company+' · ');p.append(safeLink(candidate.website,'Company site'),document.createTextNode(' · '),safeLink(candidate.source,'Directory source'));d.append(p)}card.append(d);
        }
      }
      recent.append(card);
    }
  }
  show(history.items);add(root,form,recent);
  async function poll(){
    if(current!==pageEpoch||!isOwner())return;
    try{const h=await api('studio/runs');if(current!==pageEpoch)return;show(h.items);
      if(h.items.some(r=>r.state==='running')){busy=true;submit.disabled=true;note.textContent='Public research is running…';setTimeout(poll,3000);}
      else{busy=false;refreshMode();note.textContent='Research finished. Review the latest run.';recent.querySelector('details')?.setAttribute('open','');}
    }catch(e){if(current===pageEpoch){busy=false;refreshMode();note.textContent=e.message;}}
  }
  if(history.items.some(r=>r.state==='running')){busy=true;refreshMode();setTimeout(poll,3000);}
  form.addEventListener('submit',async e=>{
    e.preventDefault();busy=true;submit.disabled=true;
    const body={provider:mode.value==='web'?'public_web':model.value,mode:mode.value,objective:mode.value==='web'||mode.value==='adaptive_web'?'evidence_gaps':objective.value,sector:sector.value,limit:Number(limit.value)};
    const fingerprint=JSON.stringify(body);
    if(!pending||pending.fingerprint!==fingerprint)pending={fingerprint,key:crypto.randomUUID()};
    note.textContent=mode.value==='web'||mode.value==='adaptive_web'?'Starting public company research…':'Running model assessment…';
    try{const r=await api('studio/runs',{...body,request_key:pending.key});pending=null;if(current!==pageEpoch||!isOwner())return;
      if(r.state==='running'){setTimeout(poll,1000);return;}
      busy=false;refreshMode();note.textContent='Run '+label(r.state)+'.';show((await api('studio/runs')).items);recent.querySelector('details')?.setAttribute('open','');}
    catch(err){if(current===pageEpoch){busy=false;refreshMode();note.textContent=err.message}}
  });
}
