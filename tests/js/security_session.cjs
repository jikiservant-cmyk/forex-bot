/* Run with NODE_PATH pointing at a jsdom installation. No network. */
const assert=require('node:assert/strict'), fs=require('node:fs'), {JSDOM}=require('jsdom');
const tick=()=>new Promise(r=>setTimeout(r,0));
const ok=data=>({ok:true,status:200,json:async()=>data});
function setup(fetcher){
  const d=new JSDOM(fs.readFileSync('static/index.html','utf8'),{url:'https://test.example',runScripts:'outside-only'});
  const w=d.window;w.sessionStorage.setItem('piplab_token','old-token');w.fetch=fetcher;w.confirm=()=>true;
  w.eval(fs.readFileSync('static/app.js','utf8'));return {d,w};
}
async function run(){
  let completeOld;
  const a=setup((url)=>{
    if(url.endsWith('/snapshot'))return new Promise(resolve=>{completeOld=resolve});
    if(url.endsWith('/api/auth/login'))return Promise.resolve(ok({access_token:'new-token'}));
    if(url.endsWith('/api/session/logout'))return Promise.resolve(ok({}));
    return Promise.resolve(ok({available:false,history:[],trades:[]}));
  });
  const w=a.w;await tick();
  w.document.querySelector('#live-snapshot').click();await tick();assert.ok(completeOld);
  w.document.querySelector('#customer-exness-form').elements.account_id.value='12345';
  w.document.querySelector('#demo-exit-form').elements.target_id.value='456';
  w.document.querySelector('#signout').click();await tick();
  assert.equal(w.document.querySelector('#customer-exness-form').elements.account_id.value,'');
  assert.equal(w.document.querySelector('#demo-exit-form').elements.target_id.value,'');
  const form=w.document.querySelector('#auth-form');form.elements.email.value='a@example.test';form.elements.password.value='longpassword';
  form.dispatchEvent(new w.Event('submit',{cancelable:true}));await tick();await tick();assert.equal(w.sessionStorage.getItem('piplab_token'),'new-token');
  completeOld({status:401,ok:false,json:async()=>({})});await tick();
  assert.equal(w.sessionStorage.getItem('piplab_token'),'new-token','old 401 must not log out new user');
  assert.equal(w.document.querySelector('#auth-screen').hidden,true);a.d.window.close();

  let completeLogin;
  const b=setup(url=>url.endsWith('/api/auth/login')?new Promise(resolve=>{completeLogin=resolve}):Promise.resolve(ok({available:false,history:[],trades:[]})));
  await tick();const f=b.w.document.querySelector('#auth-form');f.elements.email.value='b@example.test';f.elements.password.value='longpassword';
  f.dispatchEvent(new b.w.Event('submit',{cancelable:true}));await tick();assert.ok(completeLogin);
  b.w.document.querySelector('#signout').click();await tick();completeLogin(ok({access_token:'late-token'}));await tick();
  assert.equal(b.w.sessionStorage.getItem('piplab_token'),null,'late login must not undo signout');
  assert.equal(b.w.document.querySelector('#auth-password').value,'');b.d.window.close();
  console.log('Session race and form clearing checks passed');
}
run().catch(e=>{console.error(e);process.exitCode=1});
