from pathlib import Path
root = Path(__file__).resolve().parents[1]
auth = (root / 'static/app-auth.js').read_text()
html = r'''<!doctype html><meta charset="utf-8"><title>username auth test</title>
<div id="auth-gate"><form id="auth-form"><label id="identity-label"></label><input id="auth-email"><input id="auth-password"><button id="auth-submit"></button><button type="button" id="auth-mode"></button><button type="button" id="auth-resend"></button></form>
<div id="username-setup" hidden><form id="username-form"><input id="new-username" required minlength="3" pattern="[A-Za-z0-9_]+"><button id="username-submit"></button></form></div>
<div id="auth-message"></div><h1 id="auth-heading"></h1><button id="sign-out" hidden></button></div>
<div id="app-content" hidden><span id="account-label"></span><span id="welcome-message"></span><span id="identity-label"></span><button id="settings-open"></button></div>
<script>
const state={ready:false, claimed:null, requests:[], failUsername:false};
const json=(obj,status=200)=>Promise.resolve(new Response(JSON.stringify(obj),{status,headers:{'Content-Type':'application/json'}}));
window.fetch=(url,opts={})=>{ const p=new URL(url,location.href).pathname, method=opts.method||'GET', body=opts.body?JSON.parse(opts.body):{}; state.requests.push({p,method,body});
 if(p==='/api/config') return json({supabaseUrl:'https://mock.supabase.co',publishableKey:'mock-key'});
 if(p==='/api/auth/username-readiness') return json({ready:state.ready});
 if(p==='/api/auth/username'&&method==='GET') return json({username:state.claimed});
 if(p==='/api/auth/username'&&method==='POST'){if(state.failUsername)return json({error:'Username is already taken.'},409); state.claimed=body.username;return json({username:body.username});}
 if(p==='/api/auth/username-login') return body.username.toLowerCase()===(state.claimed||'').toLowerCase()&&body.password==='mock-password-123' ? json({access_token:'username-session',refresh_token:'username-refresh',expires_in:3600,user:{id:'legacy-user'}}) : json({error:'bad credentials'},401);
 if(p==='/auth/v1/token') return body.email==='legacy@example.test'&&body.password==='mock-password-123' ? json({access_token:'email-session',refresh_token:'email-refresh',expires_in:3600,user:{id:'legacy-user',email:'legacy@example.test'}}) : json({error:'bad credentials'},400);
 if(p==='/auth/v1/user') return json({id:'legacy-user',email:'legacy@example.test',email_confirmed_at:'2026-01-01T00:00:00Z'});
 if(p==='/auth/v1/logout') return json({});
 return json({error:'unexpected '+p},404);
};
</script>
<script>__AUTH_JS__</script>
<script>
(async()=>{const out=document.createElement('pre');out.id='test-result';document.body.append(out);const check=(ok,msg)=>{if(!ok)throw Error(msg);out.textContent+='PASS '+msg+'\n';};
const wait=async(fn)=>{for(let i=0;i<100;i++){if(fn())return;await new Promise(r=>setTimeout(r,10));}throw Error('timed out waiting for UI; disabled='+document.querySelector('#auth-submit').disabled+' message='+document.querySelector('#auth-message').textContent);};
const submit=async(form)=>{form.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,30));};
try{
 await wait(()=>!document.querySelector('#auth-submit').disabled);
 document.querySelector('#auth-email').value='legacy@example.test';document.querySelector('#auth-password').value='mock-password-123';await submit(document.querySelector('#auth-form'));
 await wait(()=>!document.querySelector('#app-content').hidden);
 check(document.querySelector('#username-setup').hidden,'readiness false keeps email-auth account usable');
 check(document.querySelector('#account-label').textContent==='Signed in','email auth uses a neutral account label');
 check(!document.body.innerText.includes('legacy@example.test'),'email auth does not expose email in active UI');
 document.querySelector('#sign-out').click();await new Promise(r=>setTimeout(r,10));state.ready=true;
 document.querySelector('#auth-email').value='legacy@example.test';document.querySelector('#auth-password').value='mock-password-123';await submit(document.querySelector('#auth-form'));
 await wait(()=>!document.querySelector('#username-setup').hidden);
 check(document.querySelector('#app-content').hidden,'verified account offered username setup when ready');
 document.querySelector('#new-username').value='Trent_One';state.failUsername=true;await submit(document.querySelector('#username-form'));
 check(document.querySelector('#auth-message').textContent==='Username is already taken.','username claim conflict displays server error');
 check(!document.querySelector('#username-setup').hidden,'claim conflict keeps setup available for retry');
 state.failUsername=false;await submit(document.querySelector('#username-form'));
 await wait(()=>!document.querySelector('#app-content').hidden);
 check(state.claimed==='Trent_One','username setup submitted and persisted username');
 check(document.querySelector('#welcome-message').textContent==='Welcome, Trent_One','welcome displays claimed username');
 check(!document.body.innerText.includes('legacy@example.test'),'username claim does not expose email in active UI');
 document.querySelector('#sign-out').click();await new Promise(r=>setTimeout(r,10));
 document.querySelector('#auth-email').value='trent_one';document.querySelector('#auth-password').value='mock-password-123';await submit(document.querySelector('#auth-form'));
 await wait(()=>!document.querySelector('#app-content').hidden);
 check(document.querySelector('#account-label').textContent==='Signed in','username login succeeds without exposing email');
 check(document.querySelector('#welcome-message').textContent==='Welcome, Trent_One','username login restores username welcome');
 document.querySelector('#sign-out').click();await new Promise(r=>setTimeout(r,10));
 document.querySelector('#auth-email').value='bad_name';document.querySelector('#auth-password').value='wrong';await submit(document.querySelector('#auth-form'));
 check(document.querySelector('#auth-message').textContent==='That username and password were not accepted.','invalid username/password shows expected error');
 document.querySelector('#auth-email').value='legacy@example.test';document.querySelector('#auth-password').value='mock-password-123';await submit(document.querySelector('#auth-form'));
 await wait(()=>!document.querySelector('#app-content').hidden);
 check(document.querySelector('#account-label').textContent==='Signed in','email sign-in remains supported after username flow');
 check(!document.body.innerText.includes('legacy@example.test'),'email sign-in does not expose email in active UI');
 out.dataset.status='PASS';
 }catch(e){out.dataset.status='FAIL';out.textContent+='FAIL '+e.stack;}
})();
</script>'''.replace('__AUTH_JS__', auth)
Path(__file__).with_name('chromium_username_harness.html').write_text(html)
print('generated', Path(__file__).with_name('chromium_username_harness.html'))
