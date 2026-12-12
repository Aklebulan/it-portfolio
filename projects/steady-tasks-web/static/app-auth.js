'use strict';

(() => {
  const SESSION_KEY = 'steady-tasks-hosted-auth-v1';
  const form = document.querySelector('#auth-form');
  const email = document.querySelector('#auth-email');
  const password = document.querySelector('#auth-password');
  const status = document.querySelector('#auth-message');
  const app = document.querySelector('#app-content');
  const gate = document.querySelector('#auth-gate');
  const modeButton = document.querySelector('#auth-mode');
  const submitButton = document.querySelector('#auth-submit');
  const signOutButton = document.querySelector('#sign-out');
  const accountLabel = document.querySelector('#account-label');
  const settingsButton = document.querySelector('#settings-open');
  let config = null;
  let currentMode = 'signin';
  let session = readSession();
  let refreshPromise = null;
  // Invalidates async work whenever the signed-in identity changes.
  let sessionRevision = 0;

  function readSession() {
    try {
      const value = JSON.parse(localStorage.getItem(SESSION_KEY) || 'null');
      return value && typeof value.access_token === 'string' && typeof value.refresh_token === 'string' ? value : null;
    } catch { return null; }
  }
  function saveSession(value) {
    if (!value || typeof value.access_token !== 'string' || typeof value.refresh_token !== 'string') return false;
    const expiry = Number(value.expires_at) || (Math.floor(Date.now() / 1000) + Number(value.expires_in || 3600));
    session = { access_token: value.access_token, refresh_token: value.refresh_token, expires_at: expiry, user: value.user || session?.user || null };
    try { localStorage.setItem(SESSION_KEY, JSON.stringify(session)); return true; }
    catch { session = null; return false; }
  }
  function setStatus(text, isError = false) {
    status.textContent = text;
    status.classList.toggle('error', isError);
  }
  async function authRequest(path, payload, token = null) {
    const response = await fetch(config.supabaseUrl + '/auth/v1/' + path, {
      method: 'POST',
      headers: { apikey: config.publishableKey, 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
      body: JSON.stringify(payload)
    });
    let data = {};
    try { data = await response.json(); } catch {}
    if (!response.ok) throw new Error(data.msg || data.message || data.error_description || data.error || 'Authentication failed. Please try again.');
    return data;
  }
  function showSignedIn(user) {
    sessionRevision += 1;
    gate.hidden = true;
    app.hidden = false;
    if (settingsButton) settingsButton.hidden = false;
    signOutButton.hidden = false;
    accountLabel.textContent = user?.email || session?.user?.email || 'Signed in';
    setStatus('');
    window.dispatchEvent(new CustomEvent('steady-auth-ready'));
  }
  function showSignedOut(message = '', expectedToken = null) {
    // A late 401 from an old request must not sign out a newer session.
    if (expectedToken && session?.access_token !== expectedToken) return false;
    sessionRevision += 1;
    session = null;
    try { localStorage.removeItem(SESSION_KEY); } catch {}
    app.hidden = true;
    gate.hidden = false;
    if (settingsButton) settingsButton.hidden = true;
    signOutButton.hidden = true;
    accountLabel.textContent = '';
    window.dispatchEvent(new CustomEvent('steady-auth-signed-out'));
    form.hidden = false;
    setStatus(message);
    return true;
  }
  function setMode(mode) {
    currentMode = mode;
    const signup = mode === 'signup';
    submitButton.textContent = signup ? 'Create account' : 'Sign in';
    modeButton.textContent = signup ? 'Already have an account? Sign in' : 'New here? Create an account';
    document.querySelector('#auth-heading').textContent = signup ? 'Create your account' : 'Welcome back';
    password.autocomplete = signup ? 'new-password' : 'current-password';
    password.minLength = signup ? 8 : 1;
  }
  async function getAccessToken() {
    if (!session) throw new Error('Please sign in to continue.');
    if (session.expires_at > Math.floor(Date.now() / 1000) + 60) return session.access_token;
    if (refreshPromise) return refreshPromise;
    const startingSession = session;
    const startingRevision = sessionRevision;
    refreshPromise = (async () => {
      try {
        const fresh = await authRequest('token?grant_type=refresh_token', { refresh_token: startingSession.refresh_token });
        // Sign-out/account switch may have happened while Supabase was responding.
        if (session !== startingSession || sessionRevision !== startingRevision) {
          throw new Error('Session changed while it was being renewed.');
        }
        if (!saveSession(fresh)) throw new Error('Could not save your renewed session. Sign in again.');
        return session.access_token;
      } catch (error) {
        if (session === startingSession && sessionRevision === startingRevision) {
          showSignedOut('Your session expired. Please sign in again.', startingSession.access_token);
        }
        throw error;
      } finally { refreshPromise = null; }
    })();
    return refreshPromise;
  }
  function consumeConfirmationFragment() {
    if (!location.hash) return false;
    const params = new URLSearchParams(location.hash.slice(1));
    const access = params.get('access_token');
    const refresh = params.get('refresh_token');
    if (!access || !refresh) return false;
    const saved = saveSession({ access_token: access, refresh_token: refresh, expires_in: params.get('expires_in') || 3600, user: null });
    history.replaceState(null, '', location.pathname + location.search);
    setStatus(saved ? 'Email confirmed. Signing you in…' : 'Email confirmed, but this browser could not save the session. Please sign in.');
    return saved;
  }
  async function boot() {
    gate.hidden = false;
    app.hidden = true;
    try {
      const response = await fetch('/api/config', { cache: 'no-store' });
      config = await response.json();
      if (!response.ok) throw new Error(config.error || 'Hosted authentication is not configured yet.');
      const confirmed = consumeConfirmationFragment();
      if (session) {
        try {
          const token = await getAccessToken();
          const userResponse = await fetch(config.supabaseUrl + '/auth/v1/user', { headers: { apikey: config.publishableKey, Authorization: 'Bearer ' + token } });
          if (!userResponse.ok) throw new Error('Session expired');
          const user = await userResponse.json();
          session.user = user;
          try { localStorage.setItem(SESSION_KEY, JSON.stringify(session)); } catch {}
          showSignedIn(user);
          return;
        } catch {
          if (session) showSignedOut('Please sign in to continue.');
        }
      }
      if (confirmed) {
        try {
          const token = await getAccessToken();
          const res = await fetch(config.supabaseUrl + '/auth/v1/user', { headers: { apikey: config.publishableKey, Authorization: 'Bearer ' + token } });
          if (res.ok) { const user = await res.json(); session.user = user; showSignedIn(user); return; }
        } catch {}
      }
      setMode('signin');
      if (!status.textContent) setStatus('Sign in or create an account to keep your tasks private and synced.');
    } catch (error) {
      setStatus(error.message || 'Could not connect to authentication. Check the hosted setup.', true);
      submitButton.disabled = true;
      modeButton.disabled = true;
    }
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    submitButton.disabled = true;
    modeButton.disabled = true;
    setStatus(currentMode === 'signup' ? 'Creating account…' : 'Signing in…');
    try {
      if (currentMode === 'signup') {
        const redirectTo = location.origin + location.pathname;
        const result = await authRequest('signup?redirect_to=' + encodeURIComponent(redirectTo), { email: email.value.trim(), password: password.value });
        if (result.access_token && result.refresh_token) {
          if (!saveSession(result)) throw new Error('Account created, but this browser could not save the session. Sign in again.');
          showSignedIn(result.user);
        } else {
          form.reset();
          setStatus('Account created. Check your email to confirm your address, then sign in. If no email arrives, check the Supabase SMTP setup.');
        }
      } else {
        const result = await authRequest('token?grant_type=password', { email: email.value.trim(), password: password.value });
        if (!saveSession(result)) throw new Error('Could not save your session in this browser. Enable site storage and try again.');
        showSignedIn(result.user);
      }
      password.value = '';
    } catch (error) { setStatus(error.message || 'Authentication failed. Please try again.', true); }
    finally { submitButton.disabled = false; modeButton.disabled = false; }
  });
  modeButton.addEventListener('click', () => { setMode(currentMode === 'signin' ? 'signup' : 'signin'); setStatus(''); });
  signOutButton.addEventListener('click', async () => {
    const token = session?.access_token;
    showSignedOut('You are signed out.');
    if (token && config) { try { await authRequest('logout', {}, token); } catch {} }
  });

  window.steadyAuth = { getAccessToken, showSignedOut, getSessionVersion: () => sessionRevision };
  setMode('signin');
  boot();
})();
