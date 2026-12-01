'use strict';
let token='', cursor=null, generation=0, csrf='', sessionMode=false;
const $=id=>document.getElementById(id);
const text=(tag,value)=>{const e=document.createElement(tag);e.textContent=value;return e;};
async function api(path,body){const g=generation;const headers=sessionMode?{'X-CSRF-Token':csrf}:{Authorization:'Bearer '+token};if(body)headers['Content-Type']='application/json';const r=await fetch('/v1/'+path,{method:body?'POST':'GET',headers,body:body?JSON.stringify(body):undefined,cache:'no-store'});if(g!==generation)throw Error('Session changed');if(!r.ok)throw Error('Request failed: '+r.status);const data=await r.json();if(g!==generation)throw Error('Session changed');return data;}
async function run(fn){try{await fn();$('status').textContent='Ready';}catch(e){$('status').textContent=e.message;}}
function clear(){for(const id of ['accounts','dossier','graph','signals','health'])$(id).replaceChildren();cursor=null;$('next').disabled=true;}
function show(items){$('accounts').replaceChildren();for(const x of items){const tr=document.createElement('tr');tr.append(text('td',x.label||x.company),text('td',x.kind||'Search result'));const td=document.createElement('td'),b=text('button','View');b.addEventListener('click',()=>run(()=>detail(x.id)));td.append(b);tr.append(td);$('accounts').append(tr);}}
async function load(after=''){const r=await api('accounts?limit=50&after='+encodeURIComponent(after));show(r.items);cursor=r.next;$('next').disabled=!cursor;}
async function detail(id){const p='accounts/'+encodeURIComponent(id);const [d,g,s]=await Promise.all([api(p),api(p+'/graph'),api(p+'/signals')]);$('dossier').replaceChildren(text('h3',d.company),text('p','Qualification: '+d.qualification.status));for(const c of d.claims){$('dossier').append(text('p',c.field+' — '+JSON.stringify(c.value)+' | '+c.locator+' | '+c.observed_at));}$('graph').replaceChildren(...g.relationships.map(x=>text('li',x.entity_id+' (depth '+x.depth+', evidence '+x.via_claim+')')));$('signals').replaceChildren(...s.items.map(x=>text('li',x.type+' — '+x.hypothesis+' (unconfirmed; '+x.evidence_id+')')));}
$('connect').onclick=()=>run(async()=>{generation++;clear();token=$('token').value;$('token').value='';await load();});
$('disconnect').onclick=()=>{generation++;token='';$('token').value='';clear();$('status').textContent='Not connected';};
$('search').onclick=()=>run(async()=>{const r=await api('search',{query:$('query').value});show(r.items);cursor=null;$('next').disabled=true;});
$('all').onclick=()=>run(()=>load());$('next').onclick=()=>run(()=>load(cursor||''));
$('operations').onclick=()=>run(async()=>{$('health').textContent=JSON.stringify(await Promise.all([api('sources'),api('jobs')]),null,2);});

$('signout').onclick=()=>run(async()=>{const r=await fetch('/auth/logout',{method:'POST',headers:{'X-CSRF-Token':csrf}});if(!r.ok)throw Error('Sign-out failed');generation++;csrf='';clear();location.reload();});
(async()=>{try{const mode=await (await fetch('/auth/mode',{cache:'no-store'})).json();sessionMode=mode.mode==='oidc_session';$('session-ui').hidden=!sessionMode;$('bearer-ui').hidden=sessionMode;if(sessionMode){const r=await fetch('/auth/session',{cache:'no-store'});if(r.ok){csrf=(await r.json()).csrf;await run(()=>load());}}}catch(e){$('status').textContent='Authentication unavailable';}})();
