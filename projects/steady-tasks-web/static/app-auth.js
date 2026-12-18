'use strict';

(() => {
  const SESSION_KEY = 'steady-tasks-hosted-auth-v1';
  // Keep the signed-in display contract aligned with the username setup input.
  // Never promote an email-shaped or malformed API value into identity UI.
  const DISPLAY_USERNAME = /^[A-Za-z][A-Za-z0-9_]{2,19}$/;
  const form = document.querySelector('#auth-form');
  const email = document.querySelector('#auth-email');
  const password = document.querySelector('#auth-password');
  const status = document.querySelector('#auth-message');
  const usernameChallenge = document.querySelector('#username-challenge');
  const app = document.querySelector('#app-content');
  const gate = document.querySelector('#auth-gate');
  const modeButton = document.querySelector('#auth-mode');
  const resendButton = document.querySelector('#auth-resend');
  const submitButton = document.querySelector('#auth-submit');
  const signOutButton = document.querySelector('#sign-out');
  const accountLabel = document.querySelector('#account-label');
  const welcomeMessage = document.querySelector('#welcome-message');
  const identityLabel = document.querySelector('#identity-label');
  const usernameSetup = document.querySelector('#username-setup');
  const usernameForm = document.querySelector('#username-form');
  const usernameInput = document.querySelector('#new-username');
  const usernameSubmit = document.querySelector('#username-submit');
  const settingsButton = document.querySelector('#settings-open');
  let config = null;
  let configReady = false;
  let bootComplete = false;
  let currentMode = 'signin';
  let session = readSession();
  let refreshPromise = null;
  // Invalidates async work whenever the signed-in identity changes.
  let sessionRevision = 0;
  let verificationPending = false;
  let resendTimer = null;
  let challengeLoadPromise = null;
  let challengeWidgetId = null;
  let challengeToken = null;

  // Fail closed from the first script tick; boot enables these only after the
  // public config has loaded and any saved session has been restored safely.
  submitButton.disabled = true;
  modeButton.disabled = true;
  resendButton.disabled = true;
  function authControlsReady() { return configReady && bootComplete; }
  function finishBoot() {
    if (!configReady) return;
    bootComplete = true;
    submitButton.disabled = false;
    modeButton.disabled = false;
    if (!resendTimer) resendButton.disabled = false;
  }

  function readSession() {
    try {
      const value = JSON.parse(localStorage.getItem(SESSION_KEY) || 'null');
      if (!value || typeof value.access_token !== 'string' || typeof value.refresh_token !== 'string') return null;
      // Older username-login sessions stored a redacted user object. Preserve
      // that UI choice on reload; this does not remove email from the JWT.
      if (value.auth_method !== 'username' && value.auth_method !== 'email') {
        value.auth_method = value.user && value.user.id && !value.user.email ? 'username' : 'email';
      }
      return value;
    } catch { return null; }
  }
  function saveSession(value) {
    if (!value || typeof value.access_token !== 'string' || typeof value.refresh_token !== 'string') return false;
    const expiry = Number(value.expires_at) || (Math.floor(Date.now() / 1000) + Number(value.expires_in || 3600));
    session = {
      access_token: value.access_token, refresh_token: value.refresh_token, expires_at: expiry,
      user: value.user || session?.user || null,
      auth_method: value.auth_method || session?.auth_method || 'email'
    };
    try { localStorage.setItem(SESSION_KEY, JSON.stringify(session)); return true; }
    catch { session = null; return false; }
  }
  function setStatus(text, isError = false) {
    status.textContent = text;
    status.classList.toggle('error', isError);
  }
  async function showUsernameChallenge() {
    if (currentMode !== 'signin' || email.value.trim().includes('@')) {
      usernameChallenge.hidden = true;
      return;
    }
    const sitekey = config?.usernameChallengeSiteKey;
    if (!sitekey) throw new Error('Username sign-in is not configured yet.');
    usernameChallenge.hidden = false;
    if (!window.turnstile) {
      if (!challengeLoadPromise) {
        challengeLoadPromise = new Promise((resolve, reject) => {
          const script = document.createElement('script');
          script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
          script.async = true;
          script.defer = true;
          script.onload = resolve;
          script.onerror = () => reject(new Error('The security check could not be loaded. Try again.'));
          document.head.appendChild(script);
        });
      }
      try { await challengeLoadPromise; }
      catch (error) { challengeLoadPromise = null; throw error; }
    }
    if (currentMode !== 'signin' || email.value.trim().includes('@')) {
      usernameChallenge.hidden = true;
      return;
    }
    if (challengeWidgetId === null) {
      challengeWidgetId = window.turnstile.render(usernameChallenge, {
        sitekey,
        action: 'username_login',
        callback: token => { challengeToken = token; setStatus('Security check complete. Sign in to continue.'); },
        'expired-callback': () => { challengeToken = null; setStatus('Security check expired. Complete it again.', true); },
        'error-callback': () => { challengeToken = null; setStatus('The security check failed to load. Try again.', true); }
      });
    }
  }
  function resetUsernameChallenge() {
    challengeToken = null;
    if (challengeWidgetId !== null && window.turnstile?.reset) window.turnstile.reset(challengeWidgetId);
  }
  function displayUsername(value) {
    if (typeof value !== 'string') return null;
    const candidate = value.trim();
    return DISPLAY_USERNAME.test(candidate) ? candidate : null;
  }
  async function authRequest(path, payload, token = null) {
    const response = await fetch(config.supabaseUrl + '/auth/v1/' + path, {
      method: 'POST',
      headers: { apikey: config.publishableKey, 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
      body: JSON.stringify(payload)
    });
    let data = {};
    try { data = await response.json(); } catch {}
    if (!response.ok) {
      if (response.status === 429) throw new Error('Too many requests. Wait a little before trying again.');
      if (path.startsWith('signup')) throw new Error('Could not create the account. Check the email and password, then try again.');
      if (path.startsWith('resend')) throw new Error('Could not request another confirmation email right now. Wait a little and try again.');
      if (path.includes('grant_type=password')) throw new Error('That email and password were not accepted.');
      throw new Error('Authentication could not be completed. Please try again.');
    }
    return data;
  }
  function showSignedIn(_user, username = null) {
    sessionRevision += 1;
    gate.hidden = true;
    app.hidden = false;
    usernameSetup.hidden = true;
    form.hidden = false;
    modeButton.hidden = false;
    if (settingsButton) settingsButton.hidden = false;
    signOutButton.hidden = false;
    // Keep email out of all signed-in identity UI. Only the authenticated
    // username endpoint supplies a display name; otherwise use a generic welcome.
    const signedInUsername = displayUsername(username);
    welcomeMessage.textContent = signedInUsername
      ? 'Welcome, ' + signedInUsername
      : 'Welcome back';
    accountLabel.textContent = 'Signed in';
    setStatus('');
    window.dispatchEvent(new CustomEvent('steady-auth-ready'));
  }
  function isCurrentSession(token, revision) {
    return session?.access_token === token && sessionRevision === revision;
  }
  async function finishSignIn(user) {
    if (!session) throw new Error('Your session could not be saved. Sign in again.');
    const token = await getAccessToken();
    const revision = sessionRevision;
    if (!isCurrentSession(token, revision)) return;
    session.user = user || session.user;
    try { localStorage.setItem(SESSION_KEY, JSON.stringify(session)); } catch {}

    // Username is an optional feature. Never let a missing secret, stale
    // PostgREST schema cache, or transient probe failure block email auth/tasks.
    let readiness = { ready: false };
    try {
      const probe = await fetch('/api/auth/username-readiness', {
        headers: { Authorization: 'Bearer ' + token }, cache: 'no-store'
      });
      if (probe.ok) readiness = await probe.json();
    } catch {}
    if (!isCurrentSession(token, revision)) return;
    if (readiness.ready !== true) { showSignedIn(user); return; }

    // A separate authenticated status read is required before offering setup.
    // If the migration becomes unavailable between checks, keep the account usable.
    let result;
    try {
      const response = await fetch('/api/auth/username', {
        headers: { Authorization: 'Bearer ' + token }, cache: 'no-store'
      });
      if (!response.ok) {
        if (isCurrentSession(token, revision)) showSignedIn(user);
        return;
      }
      result = await response.json();
    } catch {
      if (isCurrentSession(token, revision)) showSignedIn(user);
      return;
    }
    if (!isCurrentSession(token, revision)) return;
    if (displayUsername(result.username)) { showSignedIn(user, result.username); return; }
    sessionRevision += 1;
    gate.hidden = false;
    app.hidden = true;
    usernameSetup.hidden = false;
    form.hidden = true;
    modeButton.hidden = true;
    resendButton.hidden = true;
    if (settingsButton) settingsButton.hidden = true;
    signOutButton.hidden = false;
    accountLabel.textContent = 'Signed in';
    setStatus('Email verified. Choose a username to finish setting up this account.');
    usernameInput.focus();
  }
  function showSignedOut(message = '', expectedToken = null, clearStoredSession = true) {
    // A late 401 from an old request must not sign out a newer session.
    if (expectedToken && session?.access_token !== expectedToken) return false;
    sessionRevision += 1;
    session = null;
    if (clearStoredSession) { try { localStorage.removeItem(SESSION_KEY); } catch {} }
    app.hidden = true;
    gate.hidden = false;
    if (settingsButton) settingsButton.hidden = true;
    signOutButton.hidden = true;
    accountLabel.textContent = '';
    welcomeMessage.textContent = 'Welcome back';
    window.dispatchEvent(new CustomEvent('steady-auth-signed-out'));
    form.hidden = false;
    usernameSetup.hidden = true;
    modeButton.hidden = false;
    setStatus(message);
    return true;
  }
  // localStorage is shared across tabs, but the in-memory bearer token is not.
  // Invalidate this tab when another tab signs out or replaces/refreshes the
  // session; preserve the new shared value so this tab cannot erase its peer's
  // replacement login while cleaning up its own UI state.
  window.addEventListener('storage', event => {
    if (!session || (event.key !== SESSION_KEY && event.key !== null)) return;
    let currentValue = null;
    try { currentValue = JSON.stringify(session); } catch {}
    if (event.key === SESSION_KEY && event.newValue === currentValue) return;
    showSignedOut('Your session changed in another tab. Please sign in again.', null, false);
  });
  function setMode(mode) {
    currentMode = mode;
    const signup = mode === 'signup';
    if (signup) { usernameChallenge.hidden = true; resetUsernameChallenge(); }
    submitButton.textContent = signup ? 'Create account' : 'Sign in';
    modeButton.textContent = signup ? 'Already have an account? Sign in' : 'New here? Create an account';
    document.querySelector('#auth-heading').textContent = signup ? 'Create your account' : 'Welcome back';
    identityLabel.textContent = signup ? 'Email' : 'Email or username';
    email.type = signup ? 'email' : 'text';
    email.autocomplete = signup ? 'email' : 'username';
    password.autocomplete = signup ? 'new-password' : 'current-password';
    password.minLength = signup ? 8 : 1;
    if (!signup) setVerificationPending(false);
    else resendButton.hidden = !verificationPending;
  }
  function setVerificationPending(pending) {
    verificationPending = pending;
    resendButton.hidden = !pending || currentMode !== 'signup';
  }
  function cleanAuthCallbackUrl() {
    const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
    const query = new URLSearchParams(location.search);
    const callbackKeys = ['access_token', 'refresh_token', 'token_hash', 'code', 'error', 'error_code', 'error_description'];
    const hasCallback = callbackKeys.some(key => hash.has(key) || query.has(key));
    if (hasCallback) history.replaceState(null, '', location.pathname);
    return { hash, hasCallback };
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
    if (!location.hash && !location.search) return false;
    const { hash: params, hasCallback } = cleanAuthCallbackUrl();
    if (params.has('error') || params.has('error_code') || params.has('error_description')) {
      setMode('signup');
      setVerificationPending(true);
      setStatus('That email link could not be completed. It may have expired or already been used. Sign in, or enter your email to request another confirmation link.', true);
      return false;
    }
    const access = params.get('access_token');
    const refresh = params.get('refresh_token');
    if (!access || !refresh) {
      if (hasCallback) setStatus('That email link could not be completed. Sign in or try creating your account again.', true);
      return false;
    }
    const saved = saveSession({ access_token: access, refresh_token: refresh, expires_in: params.get('expires_in') || 3600, user: null });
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
      configReady = true;
      const confirmed = consumeConfirmationFragment();
      if (session) {
        try {
          const token = await getAccessToken();
          const userResponse = await fetch(config.supabaseUrl + '/auth/v1/user', { headers: { apikey: config.publishableKey, Authorization: 'Bearer ' + token } });
          if (!userResponse.ok) throw new Error('Session expired');
          const user = await userResponse.json();
          session.user = user;
          try { localStorage.setItem(SESSION_KEY, JSON.stringify(session)); } catch {}
          await finishSignIn(user);
          finishBoot();
          return;
        } catch {
          if (session) showSignedOut('Please sign in to continue.');
        }
      }
      if (confirmed) {
        try {
          const token = await getAccessToken();
          const res = await fetch(config.supabaseUrl + '/auth/v1/user', { headers: { apikey: config.publishableKey, Authorization: 'Bearer ' + token } });
          if (res.ok) { const user = await res.json(); session.user = user; await finishSignIn(user); finishBoot(); return; }
        } catch {}
      }
      if (!verificationPending) setMode('signin');
      if (!status.textContent) setStatus('Sign in or create an account to keep your tasks private and synced.');
      finishBoot();
    } catch (error) {
      setStatus(error.message || 'Could not connect to authentication. Check the hosted setup.', true);
      submitButton.disabled = true;
      modeButton.disabled = true;
      resendButton.disabled = true;
    }
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!authControlsReady()) return;
    submitButton.disabled = true;
    modeButton.disabled = true;
    setStatus(currentMode === 'signup' ? 'Creating account…' : 'Signing in…');
    let isUsernameLogin = false;
    try {
      if (currentMode === 'signup') {
        const redirectTo = location.origin + location.pathname;
        const result = await authRequest('signup?redirect_to=' + encodeURIComponent(redirectTo), { email: email.value.trim(), password: password.value });
        if (result.access_token && result.refresh_token) {
          if (!saveSession(result)) throw new Error('Account created, but this browser could not save the session. Sign in again.');
          await finishSignIn(result.user);
        } else {
          password.value = '';
          setMode('signup');
          setVerificationPending(true);
          setStatus('Account request received. Check your inbox and spam/junk folder for a confirmation link, then return here to sign in. If it does not arrive, request another email below.');
        }
      } else {
        const identifier = email.value.trim();
        let result;
        if (identifier.includes('@')) {
          result = await authRequest('token?grant_type=password', { email: identifier, password: password.value });
        } else {
          isUsernameLogin = true;
          await showUsernameChallenge();
          if (!challengeToken) {
            setStatus('Complete the security check before signing in.', true);
            return;
          }
          const response = await fetch('/api/auth/username-login', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: identifier, password: password.value, challenge_token: challengeToken })
          });
          result = await response.json().catch(() => ({}));
          if (!response.ok) {
            if (response.status === 429) throw new Error('Too many sign-in attempts. Wait a little before trying again.');
            throw new Error(response.status === 503 ? 'Username sign-in is temporarily unavailable.' : 'That username and password were not accepted.');
          }
        }
        result.auth_method = identifier.includes('@') ? 'email' : 'username';
        if (!saveSession(result)) throw new Error('Could not save your session in this browser. Enable site storage and try again.');
        await finishSignIn(result.user);
      }
      password.value = '';
    } catch (error) { setStatus(error.message || 'Authentication failed. Please try again.', true); }
    finally {
      if (isUsernameLogin) resetUsernameChallenge();
      submitButton.disabled = !authControlsReady();
      modeButton.disabled = !authControlsReady();
    }
  });
  usernameForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (!usernameInput.reportValidity()) return;
    usernameSubmit.disabled = true;
    setStatus('Saving username…');
    try {
      const token = await getAccessToken();
      const revision = sessionRevision;
      if (!isCurrentSession(token, revision)) return;
      const response = await fetch('/api/auth/username', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
        body: JSON.stringify({ username: usernameInput.value.trim() })
      });
      const result = await response.json().catch(() => ({}));
      if (!isCurrentSession(token, revision)) return;
      if (!response.ok) {
        // The feature may have gone offline after readiness passed. Do not
        // strand an existing authenticated account at the setup screen.
        if (response.status === 503) { showSignedIn(session?.user); return; }
        throw new Error(result.error || 'Could not save that username. Try another.');
      }
      showSignedIn(session?.user, result.username);
    } catch (error) { setStatus(error.message || 'Could not save your username. Please try again.', true); }
    finally { usernameSubmit.disabled = false; }
  });
  email.addEventListener('input', () => {
    const identifier = email.value.trim();
    if (currentMode === 'signin' && identifier && !identifier.includes('@')) {
      showUsernameChallenge().catch(error => setStatus(error.message || 'Could not load the security check.', true));
    } else {
      usernameChallenge.hidden = true;
      resetUsernameChallenge();
    }
  });
  modeButton.addEventListener('click', () => {
    if (!authControlsReady()) return;
    setMode(currentMode === 'signin' ? 'signup' : 'signin');
    setVerificationPending(false);
    setStatus('');
  });
  resendButton.addEventListener('click', async () => {
    if (!authControlsReady()) return;
    if (!email.checkValidity()) { email.reportValidity(); return; }
    resendButton.disabled = true;
    setStatus('Requesting another confirmation email…');
    try {
      const redirectTo = location.origin + location.pathname;
      await authRequest('resend?redirect_to=' + encodeURIComponent(redirectTo), { type: 'signup', email: email.value.trim() });
      setStatus('If this address has a pending confirmation, another email should arrive shortly. Check spam/junk too.');
      let seconds = 30;
      resendButton.textContent = 'Try resending in ' + seconds + ' seconds';
      clearInterval(resendTimer);
      resendTimer = setInterval(() => {
        seconds -= 1;
        if (seconds <= 0) {
          clearInterval(resendTimer);
          resendTimer = null;
          resendButton.disabled = false;
          resendButton.textContent = 'Resend confirmation email';
        } else resendButton.textContent = 'Try resending in ' + seconds + ' seconds';
      }, 1000);
    } catch (error) {
      setStatus(error.message || 'Could not request another email. Please try again later.', true);
      resendButton.disabled = false;
    }
  });
  signOutButton.addEventListener('click', async () => {
    const token = session?.access_token;
    showSignedOut('You are signed out.');
    if (token && config) { try { await authRequest('logout', {}, token); } catch {} }
  });

  window.steadyAuth = { getAccessToken, showSignedOut, getSessionVersion: () => sessionRevision };
  setMode('signin');
  boot();
})();
