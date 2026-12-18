'use strict';
// Dependency-free deterministic DOM/VM regression tests for app-auth.js.
// All auth/API traffic is mocked; this does not test a hosted Supabase account.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '../static/app-auth.js'), 'utf8');
const ids = ['auth-form','auth-email','auth-password','auth-message','username-challenge','app-content','auth-gate','auth-mode','auth-resend','auth-submit','sign-out','account-label','welcome-message','identity-label','username-setup','username-form','new-username','username-submit','settings-open','auth-heading'];
class FakeElement {
  constructor(id) { this.id=id; this.hidden=false; this.disabled=false; this.value=''; this.textContent=''; this.type=''; this.autocomplete=''; this.minLength=0; this.maxLength=0; this.listeners={}; this.classes=new Set(); this.classList={toggle:(name,on)=>on?this.classes.add(name):this.classes.delete(name)}; this.valid=true; this.focused=false; }
  addEventListener(type, fn) { this.listeners[type]=fn; }
  reportValidity() { return this.valid; }
  checkValidity() { return this.valid; }
  focus() { this.focused=true; }
}
function response(data, status=200) { return {ok: status>=200&&status<300, status, json:async()=>data}; }
function deferred() { let resolve; const promise=new Promise(r=>resolve=r); return {promise,resolve}; }
async function tick() { await new Promise(r=>setImmediate(r)); }
function makeApp(options={}) {
  const elements=Object.fromEntries(ids.map(id=>[id,new FakeElement(id)]));
  const calls=[]; const storage=new Map(Object.entries(options.storage || {})); const windowListeners={};
  const routes=options.fetch || (async (url, init={})=>{
    const path=new URL(url,'http://local').pathname;
    if(path==='/api/config') return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock-key'});
    if(path==='/auth/v1/token') return response({access_token:'token-A',refresh_token:'refresh-A',expires_in:3600,user:{id:'A',email:'a@example.test'}});
    if(path==='/api/auth/username-readiness') return response({ready:true});
    if(path==='/api/auth/username' && (init.method||'GET')==='GET') return response({username:'Trent_One'});
    if(path==='/api/auth/username' && init.method==='POST') return response({username:'New_Name'});
    if(path==='/api/auth/username-login') return response({access_token:'token-U',refresh_token:'refresh-U',expires_in:3600,user:{id:'U'}});
    return response({},404);
  });
  const context={
    document:{querySelector(sel){return elements[sel.slice(1)]||null;}},
    window:{turnstile:{render(_el,opts){opts.callback('mock-turnstile-token');return 'widget';},reset(){}},dispatchEvent(){},addEventListener(type,fn){windowListeners[type]=fn;}}, CustomEvent:class{constructor(type){this.type=type;}},
    localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},
    fetch:async (url,init)=>{
      const path=new URL(url,'http://local').pathname;
      calls.push({url:String(url),path,init,body:init?.body?JSON.parse(init.body):null});
      return routes(url,init);
    },
    location:{hash:'',search:'',origin:'http://local',pathname:'/'},
    history:{replaceState(){}}, URLSearchParams, Date, Math, JSON, Error, Number, String,
    setInterval:()=>1,clearInterval:()=>{}, console
  };
  vm.runInNewContext(source,context,{filename:'app-auth.js',timeout:1000});
  return {elements,calls,storage,context,fireStorage:event=>windowListeners.storage?.(event)};
}
async function signedIn(app,email='a@example.test') {
  const e=app.elements; await tick(); assert.equal(e['auth-submit'].disabled,false);
  e['auth-email'].value=email; e['auth-password'].value='correct horse';
  await e['auth-form'].listeners.submit({preventDefault(){}});
}
function assertEmailAbsentFromText(app,...emails) {
  const text=Object.values(app.elements).map(element=>element.textContent).join('\\n');
  for(const email of emails) assert.equal(text.includes(email),false,`private email leaked into UI text: ${email}`);
}
function savedSession(email='restore.private@example.test') {
  return JSON.stringify({access_token:'restored-token',refresh_token:'restored-refresh',expires_at:Math.floor(Date.now()/1000)+3600,auth_method:'email',user:{id:'restored-id',email}});
}
async function testFirstSetupAndSafePersonalizedGreeting() {
  const app=makeApp({fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname;
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/token')return response({access_token:'new-token',refresh_token:'r',expires_in:3600,user:{id:'new-id',email:'private@example.test'}});
    if(p==='/api/auth/username-readiness')return response({ready:true});
    if(p==='/api/auth/username'&&(!init.method||init.method==='GET'))return response({username:null});
    if(p==='/api/auth/username'&&init.method==='POST')return response({username:'<img src=x onerror=alert(1)>'});
    return response({},404);
  }});
  await signedIn(app);
  const e=app.elements;
  assert.equal(e['username-setup'].hidden,false,'first verified account should be offered setup');
  assert.equal(e['auth-form'].hidden,true);
  assert.equal(e['auth-message'].textContent,'Email verified. Choose a username to finish setting up this account.');
  assertEmailAbsentFromText(app,'private@example.test');
  e['new-username'].value='<img src=x onerror=alert(1)>';
  await e['username-form'].listeners.submit({preventDefault(){}});
  assert.equal(e['welcome-message'].textContent,'Welcome back','invalid server username must use a neutral fallback');
  assert.equal(e['welcome-message'].textContent.includes('<img'),false,'untrusted markup must not render');
  assert.equal(e['app-content'].hidden,false);
  assert.equal(e['username-setup'].hidden,true);
  assertEmailAbsentFromText(app,'private@example.test');
  assert.equal(JSON.parse(app.storage.get('steady-tasks-hosted-auth-v1')).auth_method,'email');
}
async function testSavedUsernameGreetingAndGenericUnavailableFallback() {
  let app=makeApp(); await signedIn(app);
  assert.equal(app.elements['welcome-message'].textContent,'Welcome, Trent_One');
  assert.equal(app.elements['account-label'].textContent,'Signed in');
  assert.equal(app.elements['auth-email'].value,'a@example.test');
  assert.equal(app.elements['welcome-message'].textContent.includes('a@example.test'),false);
  app=makeApp({fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname;
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/token')return response({access_token:'t',refresh_token:'r',expires_in:3600,user:{id:'i',email:'secret@example.test'}});
    if(p==='/api/auth/username-readiness')return response({ready:false});
    return response({},404);
  }});
  await signedIn(app);
  assert.equal(app.elements['welcome-message'].textContent,'Welcome back');
  assert.equal(app.calls.some(c=>c.path==='/api/auth/username'),false,'must not query username when feature is unready');
}
async function testRestoredEmailSessionDisplaysUsernameOnly() {
  const privateEmail='restore.private@example.test';
  const app=makeApp({storage:{'steady-tasks-hosted-auth-v1':savedSession(privateEmail)},fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname;
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/user')return response({id:'restored-id',email:privateEmail,email_confirmed_at:'2026-01-01T00:00:00Z'});
    if(p==='/api/auth/username-readiness')return response({ready:true});
    if(p==='/api/auth/username')return response({username:'Restored_User'});
    return response({},404);
  }});
  await tick();
  assert.equal(app.elements['app-content'].hidden,false,'saved session should restore the app');
  assert.equal(app.elements['welcome-message'].textContent,'Welcome, Restored_User');
  assert.equal(app.elements['account-label'].textContent,'Signed in');
  assert.equal(app.elements['auth-message'].textContent,'');
  assertEmailAbsentFromText(app,privateEmail);
  assert.equal(app.calls.some(call=>call.path==='/auth/v1/user'),true,'restoration must validate the saved auth session');
  assert.equal(app.calls.some(call=>call.path==='/api/auth/username'),true,'restoration must fetch the current account username');
}
async function testRestoredSessionWithoutUsernameShowsSetupNotEmail() {
  const privateEmail='unclaimed.private@example.test';
  const app=makeApp({storage:{'steady-tasks-hosted-auth-v1':savedSession(privateEmail)},fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname;
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/user')return response({id:'restored-id',email:privateEmail,email_confirmed_at:'2026-01-01T00:00:00Z'});
    if(p==='/api/auth/username-readiness')return response({ready:true});
    if(p==='/api/auth/username')return response({username:null});
    return response({},404);
  }});
  await tick();
  assert.equal(app.elements['username-setup'].hidden,false,'restored account without a username should be prompted to choose one');
  assert.equal(app.elements['app-content'].hidden,true);
  assert.match(app.elements['auth-message'].textContent,/Choose a username/);
  assertEmailAbsentFromText(app,privateEmail);
}
async function testEmailShapedApiUsernameIsNeverDisplayed() {
  const privateEmail='not-a-username@example.test';
  const app=makeApp({fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname;
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/token')return response({access_token:'t',refresh_token:'r',expires_in:3600,user:{id:'i',email:privateEmail}});
    if(p==='/api/auth/username-readiness')return response({ready:true});
    if(p==='/api/auth/username')return response({username:privateEmail});
    return response({},404);
  }});
  await signedIn(app,privateEmail);
  assert.equal(app.elements['username-setup'].hidden,false,'malformed username response should lead to neutral setup UI');
  assertEmailAbsentFromText(app,privateEmail);
}
async function testStaleUsernameResponseCannotReplaceNextAccount() {
  const hold=deferred(), started=deferred(); let delay=true;
  const app=makeApp({fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname;
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/token'){
      const email=JSON.parse(init.body).email; const token=email.startsWith('first')?'first-token':'second-token';
      return response({access_token:token,refresh_token:token+'-r',expires_in:3600,user:{id:token,email}});
    }
    if(p==='/api/auth/username-readiness')return response({ready:true});
    if(p==='/api/auth/username'&&(!init.method||init.method==='GET')){
      const token=init.headers.Authorization.slice(7);
      if(token==='first-token'&&delay){started.resolve(); await hold.promise;}
      return response({username:token==='first-token'?'FirstUser':'SecondUser'});
    }
    return response({},404);
  }});
  const e=app.elements; await tick();
  e['auth-email'].value='first@example.test';e['auth-password'].value='pw';
  const first=e['auth-form'].listeners.submit({preventDefault(){}});
  await Promise.race([started.promise,new Promise((_,rej)=>setTimeout(()=>rej(Error('first username GET did not start')),1000))]);
  app.context.window.steadyAuth.showSignedOut('You are signed out.'); delay=false;
  e['auth-email'].value='second@example.test';e['auth-password'].value='pw';
  await e['auth-form'].listeners.submit({preventDefault(){}});
  assert.equal(e['welcome-message'].textContent,'Welcome, SecondUser');
  assertEmailAbsentFromText(app,'first@example.test','second@example.test');
  hold.resolve(); await first;
  assert.equal(e['welcome-message'].textContent,'Welcome, SecondUser','late first-account response must be ignored');
  assertEmailAbsentFromText(app,'first@example.test','second@example.test');
}
async function testCrossTabSessionReplacementInvalidatesMemoryAndPreservesNewSession() {
  const app=makeApp(); await signedIn(app);
  const key='steady-tasks-hosted-auth-v1';
  const previous=app.storage.get(key);
  const replacement=JSON.stringify({access_token:'other-tab-token',refresh_token:'other-tab-refresh',expires_at:Math.floor(Date.now()/1000)+3600,user:{id:'other-tab-user'}});
  app.storage.set(key,replacement);
  app.fireStorage({key,oldValue:previous,newValue:replacement});
  assert.equal(app.elements['app-content'].hidden,true,'a replaced shared session must close this tab');
  assert.match(app.elements['auth-message'].textContent,/changed in another tab/);
  assert.equal(app.storage.get(key),replacement,'local cleanup must not erase the other tab\'s replacement session');
  await assert.rejects(app.context.window.steadyAuth.getAccessToken(),/Please sign in/,'old in-memory bearer token must no longer be available');

  const cleared=makeApp(); await signedIn(cleared);
  cleared.storage.delete(key);
  cleared.fireStorage({key:null,oldValue:null,newValue:null});
  assert.equal(cleared.elements['app-content'].hidden,true,'localStorage.clear() in another tab must also invalidate this tab');
}
async function testSetupErrorsAndFeatureDisappearing() {
  let status=500;
  const app=makeApp({fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname;
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/token')return response({access_token:'t',refresh_token:'r',expires_in:3600,user:{id:'i'}});
    if(p==='/api/auth/username-readiness')return response({ready:true});
    if(p==='/api/auth/username'&&(!init.method||init.method==='GET'))return response({username:null});
    if(p==='/api/auth/username'&&init.method==='POST')return response({error:'not saved'},status);
    return response({},404);
  }});
  await signedIn(app); const e=app.elements;
  e['new-username'].value='Valid_Name';
  await e['username-form'].listeners.submit({preventDefault(){}});
  assert.equal(e['username-setup'].hidden,false,'ordinary setup failure must keep setup available');
  assert.equal(e['auth-message'].classes.has('error'),true);
  assert.equal(e['app-content'].hidden,true);
  status=503;
  await e['username-form'].listeners.submit({preventDefault(){}});
  assert.equal(e['app-content'].hidden,false,'503 after readiness should not strand a signed-in account');
  assert.equal(e['welcome-message'].textContent,'Welcome back');
}
async function testUsernameLoginUsesProxyAndKeepsEmailOutOfUi() {
  const calls=[];
  const app=makeApp({fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname; const body=init.body?JSON.parse(init.body):null;
    calls.push({p,init,body});
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock',usernameChallengeSiteKey:'mock-site-key'});
    if(p==='/api/auth/username-login')return response({access_token:'user-token',refresh_token:'r',expires_in:3600,user:{id:'user-id'}});
    if(p==='/api/auth/username-readiness')return response({ready:false});
    return response({},404);
  }});
  await tick(); const e=app.elements;
  e['auth-email'].value='Trent_One'; e['auth-password'].value='correct horse';
  await e['auth-form'].listeners.submit({preventDefault(){}});
  const login=calls.find(c=>c.p==='/api/auth/username-login');
  assert.deepEqual(login.body,{username:'Trent_One',password:'correct horse',challenge_token:'mock-turnstile-token'});
  assert.equal(e['welcome-message'].textContent,'Welcome back');
  assert.equal(e['account-label'].textContent,'Signed in');
  assert.equal(e['welcome-message'].textContent.includes('@'),false);
  assert.equal(JSON.parse(app.storage.get('steady-tasks-hosted-auth-v1')).auth_method,'username');
}
async function testEmailLoginAndResendFlow() {
  const calls=[];
  const app=makeApp({fetch:async(url,init={})=>{
    const p=new URL(url,'http://local').pathname; const body=init.body?JSON.parse(init.body):null;
    calls.push({p,init,body,url:String(url)});
    if(p==='/api/config')return response({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock'});
    if(p==='/auth/v1/token')return response({access_token:'email-token',refresh_token:'r',expires_in:3600,user:{id:'i',email:body.email}});
    if(p==='/api/auth/username-readiness')return response({ready:false});
    if(p==='/auth/v1/signup')return response({});
    if(p==='/auth/v1/resend')return response({});
    return response({},404);
  }});
  await signedIn(app,'member@example.test');
  assert.equal(app.elements['welcome-message'].textContent,'Welcome back');
  assert.equal(calls.some(c=>c.p==='/auth/v1/token'&&c.body.email==='member@example.test'),true,'email signin must use password grant');
  const e=app.elements;
  app.context.window.steadyAuth.showSignedOut('');
  await e['auth-mode'].listeners.click();
  assert.equal(e['auth-email'].type,'email','account creation must continue to request an email address');
  assert.equal(e['identity-label'].textContent,'Email');
  e['auth-email'].value='pending@example.test'; e['auth-password'].value='password123';
  await e['auth-form'].listeners.submit({preventDefault(){}});
  assert.equal(e['auth-resend'].hidden,false,'confirmation-required signup exposes resend');
  assert.deepEqual(app.calls.find(c=>c.path==='/auth/v1/signup').body,{email:'pending@example.test',password:'password123'});
  await e['auth-resend'].listeners.click();
  const resend=calls.find(c=>c.p==='/auth/v1/resend');
  assert.equal(resend.body.type,'signup'); assert.equal(resend.body.email,'pending@example.test');
  assert.match(e['auth-message'].textContent,/another email should arrive shortly/);
}
(async()=>{
  const tests=[testFirstSetupAndSafePersonalizedGreeting,testSavedUsernameGreetingAndGenericUnavailableFallback,testRestoredEmailSessionDisplaysUsernameOnly,testRestoredSessionWithoutUsernameShowsSetupNotEmail,testEmailShapedApiUsernameIsNeverDisplayed,testStaleUsernameResponseCannotReplaceNextAccount,testCrossTabSessionReplacementInvalidatesMemoryAndPreservesNewSession,testSetupErrorsAndFeatureDisappearing,testUsernameLoginUsesProxyAndKeepsEmailOutOfUi,testEmailLoginAndResendFlow];
  for(const test of tests){ await test(); console.log('PASS',test.name); }
  console.log(`PASS ${tests.length} deterministic frontend VM tests`);
})().catch(error=>{console.error(error.stack||error);process.exitCode=1;});
