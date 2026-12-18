'use strict';

(() => {
  const button = document.querySelector('#push-enable');
  const disableButton = document.querySelector('#push-disable');
  const status = document.querySelector('#push-status');
  if (!button || !status) return;
  let config = null;
  let busy = false;
  const setStatus = (text, error = false) => {
    status.textContent = text;
    status.classList.toggle('error', error);
  };
  const ui = () => {
    const supported = !!(window.isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window);
    const permission = supported ? Notification.permission : 'unsupported';
    button.hidden = !supported || permission === 'denied';
    disableButton.hidden = !supported || permission !== 'granted';
    button.disabled = busy;
    disableButton.disabled = busy;
  };
  async function init() {
    try {
      const response = await fetch('/api/config', { cache: 'no-store' });
      config = await response.json();
      if (!response.ok) throw new Error('Hosted push configuration is unavailable.');
      if (!config.vapidPublicKey) setStatus('Phone push is not configured on the server yet.');
      else if (!window.isSecureContext || !('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) setStatus('Phone push needs HTTPS (or localhost) and a supported browser. On iPhone/iPad, install this site to the Home Screen first.');
      else if (Notification.permission === 'denied') setStatus('Notifications are blocked in browser settings. Change that there before opting in.', true);
      else setStatus('Off. Choose Enable phone notifications to opt in; the browser will ask permission after your tap.');
      ui();
    } catch { setStatus('Could not load notification settings.', true); }
  }
  function decodeKey(encoded) {
    if (typeof encoded !== 'string' || !/^[A-Za-z0-9_-]{80,100}$/.test(encoded)) throw new Error('The server push key is invalid.');
    const padded = encoded.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - encoded.length % 4) % 4);
    const raw = atob(padded);
    return Uint8Array.from(raw, c => c.charCodeAt(0));
  }
  async function rpc(name, args) {
    const token = await window.steadyAuth.getAccessToken();
    const response = await fetch(config.supabaseUrl + '/rest/v1/rpc/' + name, {
      method: 'POST',
      headers: { apikey: config.publishableKey, Authorization: 'Bearer ' + token, 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(args), cache: 'no-store'
    });
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) window.steadyAuth.showSignedOut('Please sign in again.', token);
      throw new Error('Could not save phone notification settings.');
    }
    return response.status === 204 ? null : response.json();
  }
  async function enable() {
    if (busy) return;
    if (!window.steadyAuth || !config?.vapidPublicKey) return setStatus('Phone push is not ready on this server.', true);
    busy = true; ui();
    let subscription = null;
    try {
      // Permission prompt is intentionally called directly from this button gesture.
      const permission = await Notification.requestPermission();
      if (permission !== 'granted') throw new Error(permission === 'denied' ? 'Notifications were denied. Enable them in browser settings to continue.' : 'Notification permission was not granted.');
      const registration = await navigator.serviceWorker.register('/service-worker.js', { scope: '/' });
      await navigator.serviceWorker.ready;
      const manager = registration.pushManager;
      subscription = await manager.getSubscription();
      if (!subscription) subscription = await manager.subscribe({ userVisibleOnly: true, applicationServerKey: decodeKey(config.vapidPublicKey) });
      const json = subscription.toJSON();
      if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) throw new Error('The browser returned an incomplete push subscription.');
      await rpc('upsert_reminder_push_subscription', { p_endpoint: json.endpoint, p_p256dh: json.keys.p256dh, p_auth_secret: json.keys.auth });
      setStatus('Phone notifications enabled on this device.');
    } catch (error) {
      let message = error?.message || 'Could not enable phone notifications.';
      if (subscription) {
        let revoked = false;
        try { revoked = (await rpc('revoke_reminder_push_subscription', { p_endpoint: subscription.endpoint })) === true; } catch {}
        // Keep the browser endpoint unless the authenticated server confirms revocation.
        if (revoked) {
          try { await subscription.unsubscribe(); } catch {}
        } else {
          message += ' The browser subscription was kept because server revocation could not be confirmed.';
        }
      }
      setStatus(message, true);
    } finally { busy = false; ui(); }
  }
  async function disable() {
    if (busy) return;
    busy = true; ui();
    try {
      const registration = await navigator.serviceWorker.getRegistration('/');
      const subscription = registration && await registration.pushManager.getSubscription();
      if (subscription) {
        const endpoint = subscription.endpoint;
        const revoked = await rpc('revoke_reminder_push_subscription', { p_endpoint: endpoint });
        if (revoked !== true) throw new Error('This device subscription could not be turned off for this account.');
        if (!await subscription.unsubscribe()) throw new Error('The browser could not turn off this device subscription.');
      }
      setStatus('Phone notifications turned off on this device.');
    } catch (error) { setStatus(error?.message || 'Could not turn off phone notifications.', true); }
    finally { busy = false; ui(); }
  }
  button.addEventListener('click', enable);
  disableButton.addEventListener('click', disable);
  window.addEventListener('steady-auth-ready', ui);
  window.addEventListener('steady-auth-signed-out', () => { button.disabled = true; disableButton.disabled = true; });
  init();
})();
