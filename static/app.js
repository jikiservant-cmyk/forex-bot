const shapes={logo:'<path d="M3 16l5-5 3 3 7-8"/><path d="M14 6h4v4"/>',layers:'<path d="m3 8 9-5 9 5-9 5-9-5Z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/>',grid:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',journal:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h8M8 11h8M8 15h5"/>',shield:'<path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11Z"/><path d="m9 12 2 2 4-4"/>',chevron:'<path d="m9 18 6-6-6-6"/>',sliders:'<path d="M4 7h10M18 7h2M4 17h2m4 0h10M14 4v6M6 14v6"/>',wallet:'<rect x="3" y="5" width="18" height="15" rx="2"/><path d="M3 9h18M16 15h2"/>',activity:'<path d="M3 12h4l3-7 4 14 3-7h4"/>',target:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',drawdown:'<path d="m3 7 6 6 4-4 8 8M16 17h5v-5"/>',clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',play:'<path d="m8 5 11 7-11 7V5Z"/>',pause:'<path d="M8 5v14M16 5v14"/>',step:'<path d="m6 5 10 7-10 7V5ZM19 5v14"/>',reset:'<path d="M4 11a8 8 0 1 1 2 6M4 5v6h6"/>',wave:'<path d="M3 12h4l2-6 4 12 3-8 2 2h3"/>',arrow:'<path d="M4 12h16m-5-5 5 5-5 5"/>',download:'<path d="M12 3v12m-4-4 4 4 4-4M4 17v3h16v-3"/>',stop:'<rect x="5" y="5" width="14" height="14" rx="2"/>'};
const icon=n=>`<svg viewBox="0 0 24 24" aria-hidden="true">${shapes[n]||''}</svg>`;
document.querySelectorAll('[data-icon]').forEach(e=>e.innerHTML=icon(e.dataset.icon));
const $=s=>document.querySelector(s); let state=null, authRequired=false; let token=sessionStorage.getItem('piplab_token')||'', authEpoch=0;
const authHeaders=()=>token?{'Authorization':`Bearer ${token}`}:{ };
function authMessage(message='', kind='error'){const box=$('#auth-message');box.textContent=message;box.hidden=!message;box.classList.toggle('info',kind==='info')}
let brokerHistoryCursor=null,brokerHistoryEnvironment=null,brokerHistoryRange=null,brokerHistoryRevision=null;
function clearExnessHistory(){const liveBox=$('#live-account-data');if(liveBox)liveBox.replaceChildren();const liveMsg=$('#live-order-message');if(liveMsg)liveMsg.textContent='Sign in to check your real account.';const liveId=$('#live-confirm-account');if(liveId)liveId.value='';for(const id of ['#live-order-form','#live-exit-form','#live-recovery-form','#live-auto-form','#live-emergency-form','#live-emergency-recovery-form','#demo-order-form','#demo-exit-form','#demo-recovery-form','#customer-strategy-preview-form','#demo-candles-form','#broker-history-form','#customer-exness-form']){const form=$(id);if(form)form.reset()}const limits=$('#demo-entry-limits-message');if(limits)limits.textContent='Sign in to check your demo entry caps.';const limitsForm=$('#demo-entry-limits-form');if(limitsForm)limitsForm.reset();const auto=$('#demo-auto-message');if(auto)auto.textContent='Sign in to check demo automation.';const autoForm=$('#demo-auto-form');if(autoForm)autoForm.reset();const preview=$('#customer-strategy-preview-message');if(preview)preview.textContent='Sign in to preview a demo signal.';const customer=$('#customer-exness-data');if(customer)customer.replaceChildren();const customerForm=$('#customer-exness-form');if(customerForm){customerForm.elements.api_key.value='';customerForm.elements.private_key.value=''}const customerMsg=$('#customer-exness-message');if(customerMsg)customerMsg.textContent='Sign in to view connections.';brokerHistoryCursor=null;brokerHistoryEnvironment=null;brokerHistoryRange=null;brokerHistoryRevision=null;const pages=$('#broker-pages-data');if(pages)pages.replaceChildren();const next=$('#broker-history-next');if(next)next.disabled=true;const pageMsg=$('#broker-pages-message');if(pageMsg)pageMsg.textContent='Sign in to browse account history.';const candles=$('#demo-candles-data');if(candles)candles.replaceChildren();const candlesMsg=$('#demo-candles-message');if(candlesMsg)candlesMsg.textContent='Sign in to load demo bid candles.';const pauseMsg=$('#demo-pause-message');if(pauseMsg)pauseMsg.textContent='Entry pause status not loaded.';const operations=$('#demo-operations');if(operations)operations.replaceChildren();const orderMsg=$('#demo-order-message');if(orderMsg)orderMsg.textContent='Broker trading is experimental and disabled by default.';const snapshot=$('#exness-demo-snapshot-data');if(snapshot)snapshot.replaceChildren();const snapshotMsg=$('#exness-demo-snapshot-message');if(snapshotMsg)snapshotMsg.textContent='No broker snapshot loaded.';const el=$('#exness-history');if(el)el.textContent='Demo history has not been loaded.';const status=$('#exness-history-message');if(status)status.textContent='Sign in to load the configured demo account activity.';const live=$('#exness-live-history');if(live)live.textContent='Real account activity has not been loaded.';const liveStatus=$('#exness-live-message');if(liveStatus)liveStatus.textContent='Sign in to check the configured real account.'}
function showAuth(message=''){clearExnessHistory();$('#auth-password').value='';$('#live-auto-message').textContent='Sign in to check real automation.';state=null;clearDashboard();authEpoch++;token='';sessionStorage.removeItem('piplab_token');$('#auth-screen').hidden=false;authMessage(message, 'info');$('#signout').hidden=true;}
let authBusy=false;
async function authenticate(action){const form=$('#auth-form');if(authBusy||!form.reportValidity())return;const epoch=authEpoch;authBusy=true;$('#auth-submit').disabled=true;$('#auth-signup').disabled=true;$('#auth-submit').textContent=action==='login'?'Signing in…':'Creating account…';authMessage('');try{const response=await fetch('/api/auth/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:form.elements.email.value,password:form.elements.password.value})});let result;try{result=await response.json()}catch{throw Error('Authentication is unavailable. Please try again later.')}if(epoch!==authEpoch)return;form.elements.password.value='';if(!response.ok)throw Error(result.detail||result.error||'Authentication failed');if(!result.access_token){authMessage(result.message||'Check your email to confirm your account.','info');return}authEpoch++;clearExnessHistory();clearDashboard();state=null;token=result.access_token;sessionStorage.setItem('piplab_token',token);$('#auth-screen').hidden=true;$('#signout').hidden=false;await refresh()}catch(error){if(epoch===authEpoch)authMessage(error.message)}finally{authBusy=false;$('#auth-submit').disabled=false;$('#auth-signup').disabled=false;$('#auth-submit').textContent='Sign In'}}
$('#auth-form').onsubmit=e=>{e.preventDefault();authenticate('login')};$('#auth-signup').onclick=()=>authenticate('signup');$('#signout').onclick=async()=>{const oldToken=token;state=null;showAuth('Signing out…');try{const r=await fetch('/api/session/logout',{method:'POST',headers:{'Authorization':`Bearer ${oldToken}`}});if(!r.ok)throw Error();authMessage('Signed out on this device.','info')}catch{authMessage('Local sign-out complete, but server sign-out could not be confirmed.','error')}};
$('#toggle-password').onclick=()=>{const field=$('#auth-password'),show=field.type==='password';field.type=show?'text':'password';$('#toggle-password').setAttribute('aria-pressed',String(show));$('#toggle-password').setAttribute('aria-label',show?'Hide password':'Show password')};
if(location.pathname==='/login'&&!token)showAuth();
function notice(text){const n=$('#notice');n.textContent=text;n.hidden=!text}
async function refresh(){if(authRequired&&!token)return;const epoch=authEpoch;try{const r=await fetch('/api/state',{cache:'no-store',headers:authHeaders()});if(epoch!==authEpoch)return;if(r.status===401){authRequired=true;showAuth('Sign in to continue.');return}if(!r.ok)throw Error('Could not load dashboard');if(token){authRequired=true;$('#signout').hidden=false}const nextState=await r.json();if(epoch!==authEpoch)return;state=nextState;render()}catch(e){if(epoch===authEpoch)notice('Connection lost. Check that the local server is running.')}}
function route(){let view=location.hash.slice(1);if(!['overview','journal','history','risk','brokers','settings'].includes(view))view='overview';document.querySelectorAll('main section').forEach(s=>s.hidden=s.id!==`view-${view}`);document.querySelectorAll('[data-view]').forEach(a=>a.classList.toggle('active',a.dataset.view===view));document.title=({overview:'Dashboard',journal:'Journal',history:'Real history',risk:'Risk controls',brokers:'Brokers',settings:'Settings'}[view])+' — PipLab'}
function clearDashboard(){
  for(const id of ['#equity','#pnl','#equity-change','#winrate','#drawdown','#quote','#market-time','#bias','#daily-pnl','#daily-budget','#chart-value'])$(id).textContent='—';
  $('#pnl').className='';$('#trade-count').textContent='No account data loaded';$('#progress').value=0;$('#progress-label').textContent='No data';
  $('#status').textContent='No data';$('#status').className='status-pill';$('#play-label').textContent='Replay unavailable';
  for(const id of ['#play','#step','#reset','#kill','#export','#save-risk'])$(id).disabled=true;
  $('#risk-form [name=risk_pct]').value='';$('#risk-form [name=daily_limit]').value='';
  $('#risk-form [name=risk_pct]').disabled=true;$('#risk-form [name=daily_limit]').disabled=true;
  $('#chart').replaceChildren();$('#chart').setAttribute('aria-label','No market data loaded');$('#legend').textContent='No account data loaded';
  $('#recent-trades').textContent='No trades loaded.';$('#journal-trades').textContent='No trades loaded.';$('#journal-count').textContent='No account data loaded';$('#position').textContent='No position data loaded.';
}
function render(){clearDashboard()}

function applyTheme(theme){
  theme=theme==='light'?'light':'dark';document.documentElement.dataset.theme=theme;
  document.querySelectorAll('[data-theme-choice]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.themeChoice===theme)));
  try{localStorage.setItem('piplab_theme',theme)}catch{};
}
let savedTheme='dark';try{savedTheme=localStorage.getItem('piplab_theme')||'dark'}catch{}
applyTheme(savedTheme);
document.querySelectorAll('[data-theme-choice]').forEach(b=>b.addEventListener('click',()=>applyTheme(b.dataset.themeChoice)));
window.addEventListener('hashchange',route);route();clearDashboard();refresh();

// Broker names are choices for a future integration, not claims of compatibility.
document.querySelectorAll('[data-broker]').forEach(button=>button.addEventListener('click',()=>{
  document.querySelectorAll('[data-broker]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
  $('#broker-choice').textContent=button.dataset.broker;
  $('#exness-check').disabled=button.dataset.broker!=='Exness';
  $('#broker-disabled-reason').textContent='This check is for the privately configured demo operator; trading requires separate enablement.';
  $('#broker-description').textContent=button.dataset.broker==='Exness'?'Direct Exness API: experimental single-operator demo tools require private configuration. No credentials are collected here.':'This broker is not integrated or verified. No credentials are collected.';
}));

$('#exness-check').addEventListener('click',async()=>{
  const button=$('#exness-check'), box=$('#broker-disabled-reason'), epoch=authEpoch;
  if(!token){box.textContent='Sign in to check the configured demo account.';return}
  button.disabled=true;box.textContent='Checking the configured demo account…';
  try{
    const response=await fetch('/api/exness/demo/check',{method:'POST',headers:authHeaders(),cache:'no-store'});
    if(epoch!==authEpoch)return;
    if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many checks. Try again later.':'Demo check unavailable or failed. Check the private server configuration.');
    const result=await response.json();if(epoch!==authEpoch)return;
    box.textContent=result.status==='demo_verified'?'Demo account verified for this check. Demo trading requires separate server enablement.':'Demo verification could not be confirmed.';
  }catch(error){if(epoch===authEpoch)box.textContent=error.message||'Demo check unavailable.'}
  finally{button.disabled=$('[data-broker="Exness"]').getAttribute('aria-pressed')!=='true'}
});

// Account activity is fetched explicitly from the configured broker.
$('#exness-history-load').addEventListener('click',async()=>{
  const button=$('#exness-history-load'), box=$('#exness-history'), msg=$('#exness-history-message'), epoch=authEpoch;
  if(!token){msg.textContent='Sign in to load demo activity.';return}
  button.disabled=true;box.textContent='';msg.textContent='Loading demo activity…';
  try{
    const response=await fetch('/api/exness/demo/deals',{method:'POST',headers:authHeaders(),cache:'no-store'});
    if(epoch!==authEpoch)return;
    if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many requests. Try again later.':'Demo history unavailable; check the private server configuration.');
    const data=await response.json();if(epoch!==authEpoch)return;
    if(data.source!=='exness_demo'||!Array.isArray(data.items))throw Error('Invalid demo history response.');
    if(!data.items.length){box.textContent='No activity returned for this short window.'}
    else{
      const table=document.createElement('table'), head=document.createElement('thead'), row=document.createElement('tr');
      ['Time (UTC)','Type','Instrument','Direction','Volume','Price'].forEach(label=>{const th=document.createElement('th');th.textContent=label;row.append(th)});head.append(row);table.append(head);
      const body=document.createElement('tbody');data.items.forEach(item=>{const tr=document.createElement('tr');['event_time','type','instrument','direction','volume','price'].forEach(field=>{const td=document.createElement('td');td.textContent=String(item[field]??'—');tr.append(td)});body.append(tr)});table.append(body);
      const wrap=document.createElement('div');wrap.className='table-wrap';wrap.append(table);box.replaceChildren(wrap);
    }
    msg.textContent=`Exness demo activity: ${data.range_from} to ${data.range_to} (UTC). First page, up to 25 records${data.has_more?'; more records available at Exness':''}. This is not complete account history.`;
  }catch(error){if(epoch===authEpoch){box.textContent='Demo activity is unavailable.';msg.textContent=error.message||'Please try again later.'}}
  finally{button.disabled=false}
});

// Real and demo accounts remain separate.
$('#exness-live-check').addEventListener('click',async()=>{
  const button=$('#exness-live-check'),msg=$('#exness-live-message'),epoch=authEpoch;
  if(!token){msg.textContent='Sign in to check the configured real account.';return}
  button.disabled=true;msg.textContent='Checking the real account…';
  try{
    const response=await fetch('/api/exness/live/check',{method:'POST',headers:authHeaders(),cache:'no-store'});
    if(epoch!==authEpoch)return;
    if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many requests. Try again later.':'Real account check unavailable. Review private configuration.');
    const data=await response.json();if(epoch!==authEpoch)return;
    msg.textContent=data.status==='live_verified'?'Real account verified for this check. Read-only; trading is disabled.':'Real account verification not confirmed.';
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Real account check unavailable.'}
  finally{button.disabled=false}
});
$('#exness-live-history-load').addEventListener('click',async()=>{
  const button=$('#exness-live-history-load'),box=$('#exness-live-history'),msg=$('#exness-live-message'),epoch=authEpoch;
  if(!token){msg.textContent='Sign in to load real account activity.';return}
  button.disabled=true;box.textContent='';msg.textContent='Loading real account activity…';
  try{
    const response=await fetch('/api/exness/live/deals',{method:'POST',headers:authHeaders(),cache:'no-store'});
    if(epoch!==authEpoch)return;
    if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many requests. Try again later.':'Real account history unavailable. Review private configuration.');
    const data=await response.json();if(epoch!==authEpoch)return;
    if(data.source!=='exness_live'||!Array.isArray(data.items))throw Error('Invalid real account history response.');
    if(!data.items.length)box.textContent='No real account activity returned for this short window.';
    else{
      const table=document.createElement('table'),head=document.createElement('thead'),row=document.createElement('tr');
      ['Time (UTC)','Type','Instrument','Direction','Volume','Price'].forEach(label=>{const th=document.createElement('th');th.textContent=label;row.append(th)});head.append(row);table.append(head);
      const body=document.createElement('tbody');data.items.forEach(item=>{const tr=document.createElement('tr');['event_time','type','instrument','direction','volume','price'].forEach(field=>{const td=document.createElement('td');td.textContent=String(item[field]??'—');tr.append(td)});body.append(tr)});table.append(body);
      const wrap=document.createElement('div');wrap.className='table-wrap';wrap.append(table);box.replaceChildren(wrap);
    }
    msg.textContent=`Real Exness activity: ${data.range_from} to ${data.range_to} (UTC). First page, up to 25 records${data.has_more?'; more records available at Exness':''}. This is not complete account history.`;
  }catch(error){if(epoch===authEpoch){box.textContent='Real account activity is unavailable.';msg.textContent=error.message||'Please try again later.'}}
  finally{button.disabled=false}
});

let demoAccountEpoch=0;
function demoBase(){return $('#demo-account-choice').value==='customer'?'/api/customer/exness/demo':'/api/exness/demo'}
$('#demo-account-choice').addEventListener('change',()=>{demoAccountEpoch++;$('#demo-operations').replaceChildren();$('#exness-demo-snapshot-data').replaceChildren();$('#demo-order-message').textContent='Account changed. Load that account’s history before trading.';$('#demo-pause-message').textContent='Entry pause status not loaded.';$('#exness-demo-snapshot-message').textContent='No broker snapshot loaded.'});
$('#exness-demo-snapshot').addEventListener('click',async()=>{
  const button=$('#exness-demo-snapshot'),msg=$('#exness-demo-snapshot-message'),box=$('#exness-demo-snapshot-data'),epoch=authEpoch,base=demoBase(),choiceEpoch=demoAccountEpoch;
  if(!token){msg.textContent='Sign in to load a demo snapshot.';return}
  button.disabled=true;box.replaceChildren();msg.textContent='Loading demo snapshot…';
  try{
    const r=await fetch(base+'/snapshot',{method:'POST',headers:authHeaders(),cache:'no-store'});
    if(epoch!==authEpoch||choiceEpoch!==demoAccountEpoch)return;
    if(r.status===401){showAuth('Session expired. Sign in again.');return}
    if(!r.ok)throw Error(r.status===429?'Too many requests. Try again later.':'Demo snapshot unavailable; check private configuration.');
    const data=await r.json();if(epoch!==authEpoch||choiceEpoch!==demoAccountEpoch)return;
    if(!Array.isArray(data.positions)||!Array.isArray(data.orders))throw Error('Invalid demo snapshot.');
    const lines=[...data.positions.map(x=>['Position',x.position_id,x.instrument,x.direction,x.volume,x.state]),...data.orders.map(x=>['Order',x.order_id,x.instrument,x.direction,x.volume,x.state])];
    if(!lines.length)box.textContent='No open demo positions or pending orders reported.';
    else{const table=document.createElement('table'),head=document.createElement('thead'),hr=document.createElement('tr');['Type','ID','Instrument','Direction','Volume','State'].forEach(v=>{const th=document.createElement('th');th.textContent=v;hr.append(th)});head.append(hr);table.append(head);const body=document.createElement('tbody');lines.forEach(values=>{const row=document.createElement('tr');values.forEach(v=>{const td=document.createElement('td');td.textContent=String(v??'—');row.append(td)});body.append(row)});table.append(body);box.append(table)}
    msg.textContent=`Demo snapshot: ${data.positions.length} positions, ${data.orders.length} orders. Snapshot alone cannot resolve an unknown past execution.`;
  }catch(error){if(epoch===authEpoch&&choiceEpoch===demoAccountEpoch)msg.textContent=error.message||'Demo snapshot unavailable.'}
  finally{button.disabled=false}
});

// Demo broker actions use a new request ID and are never retried automatically.
async function demoRequest(path,method='GET',body){
  const epoch=authEpoch;
  const response=await fetch(path,{method,headers:{...authHeaders(),...(body?{'Content-Type':'application/json'}:{})},cache:'no-store',...(body?{body:JSON.stringify(body)}:{})});
  if(epoch!==authEpoch)throw Error('Session changed.');
  if(response.status===401){showAuth('Session expired. Sign in again.');throw Error('Session expired.')}
  if(!response.ok)throw Error(response.status===409?'Duplicate or unresolved operation. Review history and reconcile at Exness.':response.status===429?'Too many requests; wait before checking again.':'Demo request unavailable or rejected. Check operation history and Exness before resubmitting.');
  return response.json();
}
async function submitDemoOperation(form,payload){
  const msg=$('#demo-order-message'), epoch=authEpoch,base=demoBase(),choiceEpoch=demoAccountEpoch,button=form.querySelector('button[type=submit]');
  if(!token){msg.textContent='Sign in first.';return}
  if(!globalThis.crypto?.randomUUID){msg.textContent='A secure browser context is required for request IDs.';return}
  if(!confirm(`This sends a request to your ${base.includes('/customer/')?'saved customer':'configured operator'} EXNESS DEMO account. Confirm the details and monitor the result at Exness. Continue?`))return;
  const request_id=crypto.randomUUID();button.disabled=true;$('#demo-account-choice').disabled=true;msg.textContent=`Submitting demo request ${request_id}. Do not retry if the response is lost.`;
  try{
    const result=await demoRequest(base+'/orders','POST',{request_id,...payload});
    if(epoch!==authEpoch||choiceEpoch!==demoAccountEpoch)return;
    msg.textContent=`Demo request ${request_id}: ${result.state}. ${result.state==='acknowledged'?'Acknowledged is not a fill or cancellation; refresh its status.':result.state==='unknown'?'Outcome unknown: check Exness directly; do not resubmit.':'Check the operation history and broker.'}`;
    if(choiceEpoch===demoAccountEpoch)await loadDemoOperations();
  }catch(error){if(epoch===authEpoch&&choiceEpoch===demoAccountEpoch)msg.textContent=`Request ${request_id}: ${error.message} Do not blindly resubmit.`}
  finally{button.disabled=false;$('#demo-account-choice').disabled=false}
}
$('#demo-order-form').addEventListener('submit',event=>{
  event.preventDefault();const form=event.currentTarget,f=form.elements,kind=f.order_type.value==='market'?'market':'pending';
  const payload={kind,instrument:f.instrument.value,side:f.side.value,volume:f.volume.value,stop_loss_price:f.stop_loss_price.value,take_profit_price:f.take_profit_price.value};
  if(kind==='pending'){payload.order_type=f.order_type.value;payload.price=f.price.value}
  submitDemoOperation(form,payload);
});
$('#demo-exit-form').addEventListener('submit',event=>{
  event.preventDefault();const form=event.currentTarget,kind=form.elements.kind.value,id=form.elements.target_id.value;
  submitDemoOperation(form,kind==='cancel'?{kind,order_id:id}:{kind,position_id:id});
});
async function loadDemoOperations(){
  const box=$('#demo-operations'),msg=$('#demo-order-message'),epoch=authEpoch,base=demoBase(),choiceEpoch=demoAccountEpoch;
  if(!token){msg.textContent='Sign in first.';return}
  const data=await demoRequest(base+'/orders');if(epoch!==authEpoch||choiceEpoch!==demoAccountEpoch)return;
  if(!Array.isArray(data.items))throw Error('Invalid demo operation history.');
  box.replaceChildren();if(!data.items.length){box.textContent='No demo operations recorded.';return}
  const table=document.createElement('table'),head=document.createElement('thead'),hr=document.createElement('tr');
  ['Request ID','Action','Status','Operation ID','Auto-check','Check'].forEach(v=>{const th=document.createElement('th');th.textContent=v;hr.append(th)});head.append(hr);table.append(head);
  const tbody=document.createElement('tbody');data.items.forEach(item=>{const row=document.createElement('tr');[item.request_id,item.order?.kind||'market',item.state,item.operation_id||'—',item.reconciliation?`${item.reconciliation.status} (${item.reconciliation.attempts} checks)`:'Not checked'].forEach(v=>{const td=document.createElement('td');td.textContent=String(v??'—');row.append(td)});
    const cell=document.createElement('td'),button=document.createElement('button');button.type='button';button.textContent='Refresh status';button.disabled=!['acknowledged','pending'].includes(item.state);button.addEventListener('click',async()=>{button.disabled=true;try{const result=await demoRequest(base+'/orders/'+encodeURIComponent(item.request_id)+'/refresh','POST');if(epoch!==authEpoch||choiceEpoch!==demoAccountEpoch)return;msg.textContent=`Request ${item.request_id}: ${result.state}. Check the broker snapshot for current exposure.`;await loadDemoOperations()}catch(error){if(epoch===authEpoch&&choiceEpoch===demoAccountEpoch)msg.textContent=error.message}finally{button.disabled=false}});cell.append(button);row.append(cell);tbody.append(row)});table.append(tbody);box.append(table);
}
$('#demo-operations-load').addEventListener('click',async()=>{try{await loadDemoOperations()}catch(error){$('#demo-order-message').textContent=error.message}});

// This gate is not a broker-side kill switch: it never closes exposure.
async function demoEntryControl(paused){
  const msg=$('#demo-pause-message'),epoch=authEpoch,base=demoBase(),choiceEpoch=demoAccountEpoch;
  if(!token){msg.textContent='Sign in first.';return}
  if(paused===false&&!confirm('Resume new PipLab demo entries? Existing broker exposure is not checked automatically.'))return;
  try{
    const data=await demoRequest(base+'/entry-control',paused===undefined?'GET':'POST',paused===undefined?undefined:{paused});
    if(epoch!==authEpoch||choiceEpoch!==demoAccountEpoch)return;
    if(typeof data.entries_paused!=='boolean')throw Error('Invalid control response.');
    msg.textContent=data.entries_paused?'New PipLab demo entries are paused. Existing positions, pending orders and in-flight requests are NOT stopped.':'New PipLab demo entries are not paused. Existing broker exposure is not checked.';
  }catch(error){if(epoch===authEpoch&&choiceEpoch===demoAccountEpoch)msg.textContent='Entry pause state could not be confirmed. Manage exposure directly in Exness.'}
}
$('#demo-pause').addEventListener('click',()=>demoEntryControl(true));
$('#demo-resume').addEventListener('click',()=>demoEntryControl(false));
$('#demo-pause-check').addEventListener('click',()=>demoEntryControl());
$('#demo-recovery-form').addEventListener('submit',async event=>{
  event.preventDefault();const f=event.currentTarget.elements,msg=$('#demo-order-message'),epoch=authEpoch,base=demoBase(),choiceEpoch=demoAccountEpoch;
  if(!token){msg.textContent='Sign in first.';return}
  try{
    const result=await demoRequest(base+'/orders/'+encodeURIComponent(f.request_id.value)+'/recover','POST',{operation_id:f.operation_id.value});
    if(epoch!==authEpoch||choiceEpoch!==demoAccountEpoch)return;
    msg.textContent=`Verified broker operation: ${result.state}. Check current exposure in Exness; a confirmed operation is not necessarily an open position.`;
    await loadDemoOperations();
  }catch(error){if(epoch===authEpoch&&choiceEpoch===demoAccountEpoch)msg.textContent='Recovery could not be verified. No safe outcome is established; check Exness directly.'}
});

$('#demo-candles-form').addEventListener('submit',async event=>{
  event.preventDefault();const form=event.currentTarget,box=$('#demo-candles-data'),msg=$('#demo-candles-message'),epoch=authEpoch,button=form.querySelector('button[type=submit]');
  if(!token){msg.textContent='Sign in to load demo bid candles.';return}
  button.disabled=true;box.replaceChildren();msg.textContent='Loading demo bid candles…';
  try{
    const response=await fetch('/api/exness/demo/candles',{method:'POST',headers:{'Content-Type':'application/json',...authHeaders()},body:JSON.stringify({instrument:form.elements.instrument.value,timeframe:form.elements.timeframe.value}),cache:'no-store'});
    if(epoch!==authEpoch)return;
    if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many requests. Try again later.':'Demo candles unavailable. Check the private demo connection and permissions.');
    const data=await response.json();if(epoch!==authEpoch)return;
    if(data.source!=='exness_demo_bid'||!Array.isArray(data.candles))throw Error('Invalid market-data response.');
    if(!data.candles.length)box.textContent='No candles returned for this sample.';
    else{
      const table=document.createElement('table'),head=document.createElement('thead'),hr=document.createElement('tr');
      ['Open time','Open','High','Low','Close','Volume'].forEach(x=>{const th=document.createElement('th');th.textContent=x;hr.append(th)});head.append(hr);table.append(head);
      const body=document.createElement('tbody');data.candles.forEach(c=>{const row=document.createElement('tr');['time','open','high','low','close','volume'].forEach(field=>{const td=document.createElement('td');td.textContent=String(c[field]??'—');row.append(td)});body.append(row)});table.append(body);box.append(table);
    }
    msg.textContent=`Exness demo bid sample: ${data.instrument} ${data.timeframe}; ${data.candles.length} of up to ${data.requested_count} requested. The latest candle may be incomplete. Broker data is not loaded into the dashboard automatically.`;
  }catch(error){if(epoch===authEpoch){box.textContent='';msg.textContent=error.message||'Demo candles unavailable.'}}
  finally{button.disabled=false}
});

function historyUtc(input){
  if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/.test(input))throw Error('Enter both UTC dates.');
  return input.length===16?input+':00Z':input+'Z';
}
async function loadBrokerHistory(nextPage){
  const form=$('#broker-history-form'),msg=$('#broker-pages-message'),box=$('#broker-pages-data'),next=$('#broker-history-next'),submit=form.querySelector('button[type=submit]'),epoch=authEpoch;
  if(!token){msg.textContent='Sign in to browse history.';return}
  let environment,body;
  try{
    if(nextPage){if(!brokerHistoryCursor||!brokerHistoryEnvironment)throw Error('Start a new history search.');environment=brokerHistoryEnvironment;body={cursor:brokerHistoryCursor};if(environment.startsWith('customer-'))body.connection_revision=brokerHistoryRevision}
    else{environment=form.elements.environment.value;const start=historyUtc(form.elements.start.value),end=historyUtc(form.elements.end.value);if(start>=end)throw Error('Start must be before end.');body={start,end};brokerHistoryCursor=null;brokerHistoryEnvironment=null;brokerHistoryRange=null;brokerHistoryRevision=null;box.replaceChildren()}
  }catch(error){msg.textContent=error.message;return}
  submit.disabled=true;next.disabled=true;msg.textContent='Loading account history…';
  try{
    const customer=environment.startsWith('customer-'),mode=customer?environment.slice(9):environment;
    const path=customer?'/api/customer/exness/'+mode+'/history/page':'/api/exness/'+mode+'/history/page';
    const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json',...authHeaders()},body:JSON.stringify(body),cache:'no-store'});
    if(epoch!==authEpoch)return;
    if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many requests. Wait and retry this page.':'History unavailable. Check your account configuration, UTC range and provider limits.');
    const data=await response.json();if(epoch!==authEpoch)return;
    if(data.source!=='exness_'+mode||!Array.isArray(data.items)||typeof data.has_more!=='boolean'||(data.has_more&&typeof data.next_cursor!=='string')||(customer&&typeof data.connection_revision!=='string')||(customer&&nextPage&&data.connection_revision!==brokerHistoryRevision))throw Error('Invalid history response.');
    if(!nextPage){brokerHistoryEnvironment=environment;brokerHistoryRange=body.start+' to '+body.end;brokerHistoryRevision=customer?data.connection_revision:null}
    brokerHistoryCursor=data.has_more?data.next_cursor:null;box.replaceChildren();
    if(!data.items.length)box.textContent='No records on this page.';
    else{
      const table=document.createElement('table'),head=document.createElement('thead'),hr=document.createElement('tr');
      ['Time','Deal ID','Type','Instrument','Direction','Volume','Price','Profit','Currency'].forEach(x=>{const th=document.createElement('th');th.textContent=x;hr.append(th)});head.append(hr);table.append(head);
      const tbody=document.createElement('tbody');data.items.forEach(item=>{const tr=document.createElement('tr');[item.event_time,item.deal_id,item.type,item.instrument,item.direction,item.volume,item.price,item.profit?.amount,item.profit?.currency].forEach(x=>{const td=document.createElement('td');td.textContent=String(x??'—');tr.append(td)});tbody.append(tr)});table.append(tbody);box.append(table)
    }
    msg.textContent=`${customer?'My saved ': 'Operator '}${mode==='demo'?'demo':'real read-only'} Exness deals, ${brokerHistoryRange} UTC: ${data.items.length} records on this page. ${data.has_more?'More pages available.':'No further page reported.'} Provider retention may be incomplete; balance and fee events are not trades.`;
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'History unavailable.'}
  finally{submit.disabled=false;next.disabled=!brokerHistoryCursor}
}
$('#broker-history-form').addEventListener('submit',event=>{event.preventDefault();loadBrokerHistory(false)});
$('#broker-history-next').addEventListener('click',()=>loadBrokerHistory(true));

// Customer credentials are submitted only over a secure browser context and
// cleared immediately. They are never stored in browser storage or rendered.
async function loadCustomerConnections(){
  const box=$('#customer-exness-data'),msg=$('#customer-exness-message'),epoch=authEpoch;
  if(!token){msg.textContent='Sign in first.';return}
  const r=await fetch('/api/customer/exness',{headers:authHeaders(),cache:'no-store'});
  if(epoch!==authEpoch)return;
  if(r.status===401){showAuth('Session expired. Sign in again.');return}
  if(!r.ok)throw Error('Connections unavailable or not enabled.');
  const data=await r.json();if(epoch!==authEpoch)return;
  if(!Array.isArray(data.connections))throw Error('Invalid connection response.');
  box.replaceChildren();if(!data.connections.length){box.textContent='No saved Exness connections.';return}
  data.connections.forEach(connection=>{
    if(!['demo','live'].includes(connection.environment))return;
    const row=document.createElement('div'),label=document.createElement('span'),button=document.createElement('button');
    label.textContent=`${connection.environment==='demo'?'Demo':'Real read-only'} · account ${connection.account_id} · verified ${connection.verified_at}. ${connection.trading_enabled?(connection.environment==='live'?'REAL order requests enabled by server; broker compatibility and safety are not verified.':'Demo order requests enabled by server; broker permissions and safety are not verified.'):'Trading disabled.'} `;
    button.type='button';button.className='button secondary';button.textContent='Disconnect';
    button.addEventListener('click',async()=>{
      if(!confirm('Remove this stored connection? This does not revoke the key at Exness or cancel orders or close positions.'))return;
      button.disabled=true;
      try{const result=await fetch('/api/customer/exness/'+connection.environment,{method:'DELETE',headers:authHeaders(),cache:'no-store'});if(epoch!==authEpoch)return;if(result.status===401){showAuth('Session expired. Sign in again.');return}if(!result.ok)throw Error();msg.textContent='Connection removed. Revoke the key at Exness if needed; existing positions are unchanged.';await loadCustomerConnections()}
      catch{if(epoch===authEpoch)msg.textContent='Disconnection could not be confirmed. Check again.'}finally{button.disabled=false}
    });row.append(label,button);box.append(row);
  });
}
$('#customer-exness-list').addEventListener('click',async()=>{try{await loadCustomerConnections()}catch(error){$('#customer-exness-message').textContent=error.message}});
$('#customer-exness-form').addEventListener('submit',async event=>{
  event.preventDefault();const form=event.currentTarget,f=form.elements,msg=$('#customer-exness-message'),button=form.querySelector('button[type=submit]'),epoch=authEpoch;
  if(!token){f.api_key.value='';f.private_key.value='';msg.textContent='Sign in first.';return}
  if(!window.isSecureContext){f.api_key.value='';f.private_key.value='';msg.textContent='HTTPS is required before entering broker credentials.';return}
  const payload={environment:f.environment.value,gateway:f.gateway.value,account_id:f.account_id.value,api_key:f.api_key.value,private_key:f.private_key.value};
  f.api_key.value='';f.private_key.value='';button.disabled=true;msg.textContent='Verifying account and saving connection…';
  try{
    const response=await fetch('/api/customer/exness',{method:'POST',headers:{'Content-Type':'application/json',...authHeaders()},body:JSON.stringify(payload),cache:'no-store'});
    if(epoch!==authEpoch)return;if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many attempts. Wait before trying again.':'Connection could not be verified or storage is not enabled.');
    const data=await response.json();if(epoch!==authEpoch)return;
    if(data.status!=='verified'||data.environment!==payload.environment)throw Error('Connection verification was not confirmed.');
    msg.textContent='Connection verified and saved. Trading and automation are not enabled for this customer connection.';
    try{await loadCustomerConnections()}catch{if(epoch===authEpoch)msg.textContent='Connection was saved, but the list could not be refreshed. Check demo trading configuration separately.'}
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Connection unavailable.'}
  finally{payload.api_key='';payload.private_key='';button.disabled=false}
});

$('#customer-strategy-preview-form').addEventListener('submit',async event=>{
  event.preventDefault();const form=event.currentTarget,msg=$('#customer-strategy-preview-message'),button=form.querySelector('button[type=submit]'),epoch=authEpoch;
  if(!token){msg.textContent='Sign in first.';return}
  button.disabled=true;msg.textContent='Loading demo strategy preview…';
  try{
    const response=await fetch('/api/customer/exness/demo/strategy-preview',{method:'POST',headers:{'Content-Type':'application/json',...authHeaders()},body:JSON.stringify({instrument:form.elements.instrument.value,timeframe:form.elements.timeframe.value}),cache:'no-store'});
    if(epoch!==authEpoch)return;if(response.status===401){showAuth('Session expired. Sign in again.');return}
    if(!response.ok)throw Error(response.status===429?'Too many requests. Try later.':'Preview unavailable. Check your saved demo connection and recent market data.');
    const data=await response.json();if(epoch!==authEpoch)return;
    if(data.mode!=='preview_only'||data.orders_submitted!==false||data.source!=='exness_demo_bid'||!['bullish','bearish','neutral'].includes(data.signal))throw Error('Invalid preview response.');
    msg.textContent=`Demo preview: ${data.instrument} ${data.timeframe}, EMA 8/21 ${data.signal} using ${data.candles_used} closed candles; last open ${data.last_closed_candle}. No orders submitted. This is not a trading recommendation.`;
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Preview unavailable.'}
  finally{button.disabled=false}
});

for (const [id, method] of [['strategy-draft-save','PUT'], ['strategy-draft-load','GET'], ['strategy-draft-delete','DELETE']]) {
  $('#'+id).addEventListener('click', async event => {
    const button=event.currentTarget, form=$('#customer-strategy-preview-form'), msg=$('#customer-strategy-preview-message'), epoch=authEpoch;
    if(!token){msg.textContent='Sign in first.';return}
    button.disabled=true; msg.textContent='Updating demo draft…';
    try {
      const options={method,headers:{...authHeaders()},cache:'no-store'};
      if(method==='PUT'){options.headers['Content-Type']='application/json';options.body=JSON.stringify({instrument:form.elements.instrument.value,timeframe:form.elements.timeframe.value})}
      const response=await fetch('/api/customer/exness/demo/strategy-draft',options);
      if(epoch!==authEpoch)return;
      if(response.status===401){showAuth('Session expired. Sign in again.');return}
      if(!response.ok)throw Error('Draft unavailable. Check your saved demo connection and inputs.');
      const data=await response.json();if(epoch!==authEpoch)return;
      if(method==='GET'){
        if(!data.draft){msg.textContent='No demo draft saved.';return}
        if(data.draft.execution_enabled!==false)throw Error('Invalid draft response.');
        form.elements.instrument.value=data.draft.instrument;form.elements.timeframe.value=data.draft.timeframe;
        msg.textContent=data.draft.status==='connection_changed'?'Demo connection changed. Save the draft again before using it. No orders enabled.':'Demo draft loaded. No automated execution or orders enabled.';
      } else msg.textContent=method==='PUT'?'Demo draft saved. No automated execution or orders enabled.':'Demo draft deleted. No automated execution or orders enabled.';
    } catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Draft unavailable.'}
    finally{button.disabled=false}
  });
}

for (const [id, action] of [['observer-start','start'],['observer-stop','stop'],['observer-status','status']]) {
  $('#'+id).addEventListener('click', async event => {
    const button=event.currentTarget,msg=$('#customer-strategy-preview-message'),epoch=authEpoch;
    if(!token){msg.textContent='Sign in first.';return}
    button.disabled=true; msg.textContent='Checking demo observations…';
    try {
      const opts={method:action==='status'?'GET':'PUT',headers:{...authHeaders()},cache:'no-store'};
      if(action!=='status'){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify({enabled:action==='start'})}
      const response=await fetch('/api/customer/exness/demo/observer',opts);
      if(epoch!==authEpoch)return;
      if(response.status===401){showAuth('Session expired. Sign in again.');return}
      if(!response.ok)throw Error('Observer unavailable. Save a current demo draft first.');
      const data=await response.json();if(epoch!==authEpoch)return;
      if(data.mode!=='demo_observation_only'||data.orders_enabled!==false)throw Error('Invalid observer response.');
      if(action==='status')msg.textContent=`Demo observations ${data.enabled?'enabled':'stopped'}; status ${data.status||'not configured'}${data.last_signal?`, last signal ${data.last_signal}`:''}. Requires a running worker. No orders placed.`;
      else msg.textContent=data.enabled?'Demo observations enabled; a separately configured worker must run. No orders will be placed.':'Demo observations stopped. No orders were placed.';
    } catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Observer unavailable.'}
    finally{button.disabled=false}
  });
}

async function demoAutoAction(action, body){
  const msg=$('#demo-auto-message'), epoch=authEpoch;
  if(!token){msg.textContent='Sign in first.';return}
  msg.textContent='Checking demo automation…';
  try{
    const opts={method:action==='status'?'GET':'POST',headers:{...authHeaders()},cache:'no-store'};
    if(body){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body)}
    const r=await fetch('/api/customer/exness/demo/automation'+(action==='status'?'':'/'+action),opts);
    if(epoch!==authEpoch)return;
    if(r.status===401){showAuth('Session expired. Sign in again.');return}
    if(!r.ok)throw Error('Demo automation unavailable. Check configuration, draft, prices and existing authorization.');
    const data=await r.json();if(epoch!==authEpoch)return;
    if(data.mode!=='one_shot_demo'||typeof data.armed!=='boolean')throw Error('Invalid automation response.');
    msg.textContent=`Demo automation ${data.armed?'armed':'not armed'}${data.status?`; status ${data.status}`:''}${data.request_id?`; request ${data.request_id}`:''}. A worker must be running. Check demo operation history and Exness; stop does not close exposure.`;
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Demo automation unavailable.'}
}
$('#demo-auto-form').addEventListener('submit', async event=>{
  event.preventDefault();const form=event.currentTarget,button=form.querySelector('button[type=submit]');
  if(!form.reportValidity()||!form.elements.confirm_one_demo_order.checked)return;
  if(!confirm('Authorize at most one automatic DEMO order attempt at volume 0.01 using this saved draft and fixed prices? The worker may act without another confirmation.'))return;
  button.disabled=true;
  try{await demoAutoAction('arm',{side:form.elements.side.value,stop_loss_price:form.elements.stop_loss_price.value,take_profit_price:form.elements.take_profit_price.value,confirm_one_demo_order:true})}
  finally{button.disabled=false;form.elements.confirm_one_demo_order.checked=false}
});
$('#demo-auto-stop').addEventListener('click',()=>demoAutoAction('stop'));
$('#demo-auto-status').addEventListener('click',()=>demoAutoAction('status'));

async function demoEntryLimits(save){
  const form=$('#demo-entry-limits-form'),msg=$('#demo-entry-limits-message'),epoch=authEpoch;
  if(!token){msg.textContent='Sign in first.';return}
  if(save&&!form.reportValidity())return;
  try{
    const options={method:save?'PUT':'GET',headers:{...authHeaders()},cache:'no-store'};
    if(save){options.headers['Content-Type']='application/json';options.body=JSON.stringify({max_volume:form.elements.max_volume.value,daily_entry_limit:Number(form.elements.daily_entry_limit.value)})}
    const r=await fetch('/api/customer/exness/demo/entry-limits',options);if(epoch!==authEpoch)return;
    if(r.status===401){showAuth('Session expired. Sign in again.');return}
    if(!r.ok)throw Error('Customer demo caps unavailable. Check your demo connection and values.');
    const data=await r.json();if(epoch!==authEpoch)return;
    if(data.scope!=='piplab_demo_entries_only')throw Error('Invalid demo limits response.');
    form.elements.max_volume.value=data.max_volume;form.elements.daily_entry_limit.value=data.daily_entry_limit;
    msg.textContent=`PipLab demo caps: max volume ${data.max_volume}, ${data.daily_entry_limit} entry attempts per UTC day. These do not limit broker-wide activity or losses.`;
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Customer demo caps unavailable.'}
}
$('#demo-entry-limits-form').addEventListener('submit',event=>{event.preventDefault();demoEntryLimits(true)});
$('#demo-entry-limits-load').addEventListener('click',()=>demoEntryLimits(false));

async function customerLiveRequest(path,method='GET',body){
  const epoch=authEpoch;
  const r=await fetch('/api/customer/exness/live'+path,{method,headers:{...authHeaders(),...(body?{'Content-Type':'application/json'}:{})},cache:'no-store',...(body?{body:JSON.stringify(body)}:{})});
  if(epoch!==authEpoch)throw Error('Session changed.');
  if(r.status===401){showAuth('Session expired. Sign in again.');throw Error('Session expired.')}
  if(!r.ok)throw Error(r.status===409?'Real request blocked. Check pause, limits and unresolved operations.':'Real request unavailable. Check your connection, history and Exness before retrying.');
  return r.json();
}
function realAccountConfirmation(){
  const value=$('#live-confirm-account').value;
  if(!/^[0-9]{1,20}$/.test(value))throw Error('Type your saved real account ID first.');
  return value;
}
async function customerLiveAction(form,payload){
  const msg=$('#live-order-message'),epoch=authEpoch,button=form.querySelector('button[type=submit]');
  if(!token){msg.textContent='Sign in first.';return}
  let account;try{account=realAccountConfirmation()}catch(error){msg.textContent=error.message;return}
  if(!globalThis.crypto?.randomUUID){msg.textContent='A secure browser context is required.';return}
  if(!confirm(`REAL MONEY: submit this ${payload.kind} request to your REAL account ${account}? It may cause loss. Check details and monitor Exness.`))return;
  const request_id=crypto.randomUUID();button.disabled=true;msg.textContent=`Sending REAL request ${request_id}. Do not retry blindly.`;
  try{const result=await customerLiveRequest('/orders','POST',{...payload,request_id,confirm_real_money:true,confirm_account_id:account});
    if(epoch!==authEpoch)return;msg.textContent=`REAL request ${request_id}: ${result.state}. An acknowledgement is not a fill or cancellation. Check history and Exness.`;
  }catch(error){if(epoch===authEpoch)msg.textContent=`REAL request ${request_id}: ${error.message} Do not blindly resubmit.`}
  finally{button.disabled=false}
}
async function realAuto(action,form){
  const msg=$('#live-auto-message'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  let payload;
  try{
    if(action==='arm'){
      const account=realAccountConfirmation(),f=form.elements;
      if(!confirm(`REAL MONEY: authorize ONE automatic 0.01 entry on a matching crossover for account ${account}? A worker may send it later; it can cause losses.`))return;
      payload={account_id:account,instrument:f.instrument.value,timeframe:f.timeframe.value,side:f.side.value,stop_loss_price:f.stop_loss_price.value,take_profit_price:f.take_profit_price.value,confirm_one_real_order:true};
    }
    const result=await customerLiveRequest('/automation'+(action==='status'?'':'/'+action),action==='status'?'GET':'POST',payload);
    if(epoch!==authEpoch)return;
    msg.textContent=`Real automation ${result.armed?'armed':'not armed'}${result.status?'; status '+result.status:''}${result.authorization_id?'; authorization '+result.authorization_id:''}. Stop can wait for in-flight requests and does not close exposure.`;
  }catch(error){if(epoch===authEpoch)msg.textContent='Real automation unavailable. Check status and Exness; do not blindly re-arm.'}
}
$('#live-auto-form').addEventListener('submit',e=>{e.preventDefault();realAuto('arm',e.currentTarget)});
$('#live-auto-stop').addEventListener('click',()=>realAuto('stop'));
$('#live-auto-status').addEventListener('click',()=>realAuto('status'));
$('#live-order-form').addEventListener('submit',event=>{
  event.preventDefault();const form=event.currentTarget,f=form.elements,kind=f.order_type.value==='market'?'market':'pending';
  const payload={kind,instrument:f.instrument.value,side:f.side.value,volume:f.volume.value,stop_loss_price:f.stop_loss_price.value,take_profit_price:f.take_profit_price.value};
  if(kind==='pending'){payload.order_type=f.order_type.value;payload.price=f.price.value}customerLiveAction(form,payload);
});
$('#live-exit-form').addEventListener('submit',event=>{
  event.preventDefault();const f=event.currentTarget.elements,kind=f.kind.value;
  customerLiveAction(event.currentTarget,kind==='cancel'?{kind,order_id:f.target_id.value}:{kind,position_id:f.target_id.value});
});
async function liveControl(paused){
  const msg=$('#live-order-message'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  try{
    let payload;
    if(paused!==undefined){payload={paused};if(!paused){const account=realAccountConfirmation();if(!confirm(`Enable new REAL money entries for account ${account}? Existing exposure is not controlled by PipLab.`))return;payload.confirm_real_money=true;payload.confirm_account_id=account}}
    const data=await customerLiveRequest('/entry-control',paused===undefined?'GET':'POST',payload);if(epoch!==authEpoch)return;
    if(typeof data.entries_paused!=='boolean')throw Error('Invalid control response.');
    msg.textContent=data.entries_paused?'New PipLab real entries paused. Existing and in-flight exposure is NOT stopped.':'PipLab real entries are not paused. Outside activity and losses are not controlled.';
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Real entry control unavailable.'}
}
$('#live-emergency-form').addEventListener('submit',async e=>{
  e.preventDefault();const form=e.currentTarget,msg=$('#live-order-message'),epoch=authEpoch,button=form.querySelector('button');
  if(!token){msg.textContent='Sign in first. Manage exposure directly at Exness.';return}
  let account;try{account=realAccountConfirmation()}catch(error){msg.textContent=error.message;return}
  if(!globalThis.crypto?.randomUUID){msg.textContent='Secure browser context required.';return}
  const kind=form.elements.kind.value,target=form.elements.target_id.value;
  if(!confirm(`REAL MONEY: ${kind} broker ID ${target} on account ${account}? This may increase risk. Check Exness. Continue?`))return;
  const id=crypto.randomUUID();button.disabled=true;msg.textContent=`Submitting emergency ${id}. Do not retry blindly.`;
  try{const result=await customerLiveRequest('/emergency-operations','POST',{request_id:id,account_id:account,kind,target_id:target,confirm_real_emergency:true});
    if(epoch===authEpoch)msg.textContent=`Emergency ${id}: ${result.state}${result.operation_id?' · operation '+result.operation_id:''}. ACK is not completion; verify at Exness.`;
  }catch(error){if(epoch===authEpoch)msg.textContent=`Emergency ${id}: outcome not confirmed. Check history and Exness; do not blindly retry.`}finally{button.disabled=false}
});
$('#live-emergency-history').addEventListener('click',async()=>{
  const msg=$('#live-order-message'),box=$('#live-account-data'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  try{const data=await customerLiveRequest('/emergency-operations');if(epoch!==authEpoch)return;if(!Array.isArray(data.items))throw Error();
    box.replaceChildren();const pre=document.createElement('pre');pre.textContent=JSON.stringify(data.items,null,2);box.append(pre);
    msg.textContent='Emergency history is not broker execution confirmation. Check Exness.';
  }catch{if(epoch===authEpoch)msg.textContent='Emergency history unavailable; check Exness.'}
});
$('#live-emergency-recovery-form').addEventListener('submit',async e=>{
  e.preventDefault();const f=e.currentTarget.elements,msg=$('#live-order-message'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  try{const result=await customerLiveRequest('/emergency-operations/'+encodeURIComponent(f.request_id.value)+'/refresh','POST',{operation_id:f.operation_id.value});
    if(epoch===authEpoch)msg.textContent=`Emergency operation: ${result.state}. Confirm exposure directly at Exness.`;
  }catch{if(epoch===authEpoch)msg.textContent='Emergency status could not be verified. Check Exness.'}
});
$('#live-emergency-pause').addEventListener('click',async()=>{
  const msg=$('#live-order-message'),box=$('#live-account-data'),epoch=authEpoch;
  if(!token){msg.textContent='Sign in first. Manage exposure directly at Exness.';return}
  msg.textContent='Pausing PipLab entries; in-flight requests may delay this. Manage exposure directly at Exness.';
  try{const result=await customerLiveRequest('/emergency-pause','POST');if(epoch!==authEpoch)return;
    box.replaceChildren();if(result.snapshot){const pre=document.createElement('pre');pre.textContent=JSON.stringify(result.snapshot,null,2);box.append(pre)}
    msg.textContent=result.message+(result.snapshot?' Snapshot is point-in-time.':' Snapshot unavailable; check Exness directly.');
  }catch(error){if(epoch===authEpoch)msg.textContent='Pause could not be confirmed. Manage exposure directly at Exness.'}
});
$('#live-pause').addEventListener('click',()=>liveControl(true));
$('#live-resume').addEventListener('click',()=>liveControl(false));
$('#live-pause-check').addEventListener('click',()=>liveControl());
$('#live-risk-monitor-status').addEventListener('click',async()=>{
  const msg=$('#live-order-message'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  try{const data=await customerLiveRequest('/risk-monitor');if(epoch!==authEpoch)return;
    msg.textContent=`Risk observation: ${data.status}; last check ${data.last_check||'never'}; ${data.recent?'recent':'stale or unavailable'}. This does not prove the worker is running or limit broker losses.`;
  }catch{if(epoch===authEpoch)msg.textContent='Risk monitor status unavailable. Check Exness directly.'}
});
$('#live-snapshot').addEventListener('click',async()=>{
  const msg=$('#live-order-message'),box=$('#live-account-data'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  try{const data=await customerLiveRequest('/snapshot','POST');if(epoch!==authEpoch)return;
    if(!Array.isArray(data.positions)||!Array.isArray(data.orders))throw Error('Invalid real snapshot.');
    box.replaceChildren();const pre=document.createElement('pre');pre.textContent=JSON.stringify({positions:data.positions,orders:data.orders,account_state:data.account_state},null,2);box.append(pre);
    msg.textContent='Real snapshot is point-in-time and cannot resolve an unknown operation.';
  }catch(error){if(epoch===authEpoch)msg.textContent=error.message||'Real snapshot unavailable.'}
});
async function loadLiveOperations(){
  const msg=$('#live-order-message'),box=$('#live-account-data'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  const data=await customerLiveRequest('/orders');if(epoch!==authEpoch)return;
  if(!Array.isArray(data.items))throw Error('Invalid real operation history.');
  box.replaceChildren();if(!data.items.length){box.textContent='No real operations recorded.';return}
  const table=document.createElement('table'),head=document.createElement('thead'),hr=document.createElement('tr');
  ['Request ID','Action','Status','Operation ID','Check'].forEach(v=>{const th=document.createElement('th');th.textContent=v;hr.append(th)});head.append(hr);table.append(head);const tbody=document.createElement('tbody');
  data.items.forEach(item=>{const row=document.createElement('tr');[item.request_id,item.order?.kind||'market',item.state,item.operation_id||'—'].forEach(v=>{const td=document.createElement('td');td.textContent=String(v??'—');row.append(td)});
    const td=document.createElement('td'),button=document.createElement('button');button.type='button';button.textContent='Refresh';button.disabled=!['acknowledged','pending'].includes(item.state);button.addEventListener('click',async()=>{button.disabled=true;try{const result=await customerLiveRequest('/orders/'+encodeURIComponent(item.request_id)+'/refresh','POST');if(epoch!==authEpoch)return;msg.textContent=`Real operation: ${result.state}. Verify exposure in Exness.`;await loadLiveOperations()}catch(error){if(epoch===authEpoch)msg.textContent=error.message}finally{button.disabled=false}});td.append(button);row.append(td);tbody.append(row)});
  table.append(tbody);box.append(table);
}
$('#live-operations-load').addEventListener('click',async()=>{try{await loadLiveOperations()}catch(error){$('#live-order-message').textContent=error.message}});
$('#live-recovery-form').addEventListener('submit',async event=>{
  event.preventDefault();const f=event.currentTarget.elements,msg=$('#live-order-message'),epoch=authEpoch;if(!token){msg.textContent='Sign in first.';return}
  try{const result=await customerLiveRequest('/orders/'+encodeURIComponent(f.request_id.value)+'/recover','POST',{operation_id:f.operation_id.value});if(epoch!==authEpoch)return;msg.textContent=`Real operation verified: ${result.state}. Check exposure in Exness.`;await loadLiveOperations()}
  catch(error){if(epoch===authEpoch)msg.textContent='Recovery could not be verified. Do not assume the request failed; manage exposure at Exness.'}
});
