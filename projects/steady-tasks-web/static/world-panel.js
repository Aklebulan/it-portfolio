(() => {
  'use strict';
  const panel = document.querySelector('#world-panel');
  const app = document.querySelector('#app-content');
  const toggle = document.querySelector('#world-enabled');
  const rateStatus = document.querySelector('#world-rates-status');
  const rateList = document.querySelector('#world-rates-list');
  const amount = document.querySelector('#world-amount');
  const KEY = 'steady-tasks-world-enabled';
  let rates = null;
  let version = 0;
  try { toggle.checked = localStorage.getItem(KEY) !== 'false'; } catch { toggle.checked = true; }
  function renderRates() {
    rateList.replaceChildren();
    const n = Number(amount.value);
    if (!rates || !amount.value || !Number.isFinite(n) || n < 0 || n > 1e9) return;
    for (const [code, value] of Object.entries(rates.rates)) {
      const li = document.createElement('li');
      li.textContent = `${code}: ${(n * value).toLocaleString(undefined, {maximumFractionDigits: 2})}`;
      rateList.append(li);
    }
  }
  function offline() {
    rateList.replaceChildren(); rates = null;
    rateStatus.textContent = 'Connect to the internet to see exchange rates.';
  }
  async function load() {
    const requestVersion = ++version;
    panel.hidden = !toggle.checked;
    if (!toggle.checked || app.hidden) return;
    if (!navigator.onLine) { offline(); return; }
    let exchange;
    try {
      const response = await fetch('/api/world/rates', {cache: 'no-store'});
      if (!response.ok) throw new Error('Unavailable');
      exchange = {status: 'fulfilled', value: await response.json()};
    } catch { exchange = {status: 'rejected'}; }
    if (requestVersion !== version || !toggle.checked || app.hidden) return;
    if (exchange.status === 'fulfilled' && exchange.value.rates && /^\d{4}-\d{2}-\d{2}$/.test(exchange.value.date)) {
      rates = exchange.value;
      rateStatus.textContent = `Reference rates dated ${rates.date}.`;
      renderRates();
    } else { rates = null; rateList.replaceChildren(); rateStatus.textContent = 'Exchange rates are unavailable right now.'; }
  }
  toggle.addEventListener('change', () => {
    try { localStorage.setItem(KEY, String(toggle.checked)); } catch { document.querySelector('#settings-message').textContent = 'Panel preference could not be saved on this device.'; }
    load();
  });
  amount.addEventListener('input', renderRates);
  window.addEventListener('online', load);
  window.addEventListener('offline', () => { version++; if (toggle.checked) offline(); });
  new MutationObserver(load).observe(app, {attributes: true, attributeFilter: ['hidden']});
  setInterval(() => { if (!document.hidden) load(); }, 15 * 60 * 1000);
  load();
})();
