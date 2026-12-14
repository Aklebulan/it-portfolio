'use strict';

const form = document.querySelector('#task-form');
const title = document.querySelector('#title');
const deadline = document.querySelector('#deadline');
const list = document.querySelector('#task-list');
const message = document.querySelector('#message');
const search = document.querySelector('#search');
const sort = document.querySelector('#sort');
const launchWarning = document.querySelector('#launch-warning');
if (location.protocol === 'file:' && launchWarning) launchWarning.hidden = false;

let tasks = [];
let activeFilter = 'all';
let rewardUnlocked = false;
let savedMusicUrl = '';
let trophySettings = { goal: '', effort: '' };

const storage = {
  get(key) {
    try { return localStorage.getItem(key); } catch { return null; }
  },
  set(key, value) {
    try { localStorage.setItem(key, value); return true; } catch { return false; }
  },
  remove(key) {
    try { localStorage.removeItem(key); return true; } catch { return false; }
  }
};

const STORAGE_KEYS = {
  theme: 'steady-tasks-theme',
  background: 'steady-tasks-background',
  tone: 'steady-tasks-tone-enabled',
  remindersEnabled: 'steady-tasks-reminders-enabled',
  reminderTone: 'steady-tasks-reminder-tone',
  reminderFired: 'steady-tasks-reminder-fired',
  music: 'steady-tasks-music-url',
  trophy: 'steady-tasks-trophy-settings'
};

const escapeLocalDate = d => {
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
};

function duration(ms) {
  let s = Math.max(0, Math.floor(ms / 1000));
  const days = Math.floor(s / 86400);
  s %= 86400;
  const hours = Math.floor(s / 3600);
  s %= 3600;
  const minutes = Math.floor(s / 60);
  const seconds = s % 60;
  return (days ? days + 'd ' : '') + String(hours).padStart(2, '0') + 'h ' + String(minutes).padStart(2, '0') + 'm ' + String(seconds).padStart(2, '0') + 's';
}

async function api(path, method = 'GET', body) {
  const token = await window.steadyAuth.getAccessToken();
  const options = { method, headers: { Authorization: 'Bearer ' + token } };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const res = await fetch(path, options);
  let data;
  try { data = await res.json(); } catch { throw Error('The server returned an unexpected response.'); }
  if (!res.ok) {
    if (res.status === 401) window.steadyAuth.showSignedOut(data.error || 'Please sign in again.', token);
    throw Error(data.error || 'Request failed.');
  }
  return data;
}

function showMessage(text) { message.textContent = text; }
function showSettingsMessage(text) {
  const status = document.querySelector('#settings-message');
  if (status) status.textContent = text;
}

async function refresh() {
  const sessionVersion = window.steadyAuth.getSessionVersion();
  try {
    const data = await api('/api/tasks');
    // Do not paint an old account's response after sign-out/account switching.
    if (sessionVersion !== window.steadyAuth.getSessionVersion()) return;
    tasks = data.tasks;
    rewardUnlocked = tasks.some(task => !!task.completed_at);
    render();
    updateRewardLink();
    checkDueReminders();
  } catch (e) {
    if (sessionVersion === window.steadyAuth.getSessionVersion()) showMessage(e.message);
  }
}

function node(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined) el.textContent = text;
  return el;
}

function localDayNumber(value) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return null;
  return Math.floor(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86400000);
}

function updateStreak() {
  const count = document.querySelector('#streak-count');
  const completedDays = new Set(tasks.filter(task => task.completed_at).map(task => localDayNumber(task.completed_at)).filter(day => day !== null));
  const today = localDayNumber(new Date());
  let day = today;
  if (!completedDays.has(day)) day -= 1;
  let streak = 0;
  while (completedDays.has(day)) { streak += 1; day -= 1; }
  if (count) count.textContent = String(streak);
  updateTrophy(streak);
  return streak;
}

const TROPHY_TIERS = [
  { days: 60, name: 'Opal', className: 'opal' },
  { days: 30, name: 'Diamond', className: 'diamond' },
  { days: 14, name: 'Gold', className: 'gold' },
  { days: 7, name: 'Silver', className: 'silver' },
  { days: 3, name: 'Bronze', className: 'bronze' }
];

function updateTrophy(streak) {
  const section = document.querySelector('#trophy-section');
  const coin = document.querySelector('#trophy-coin');
  const name = document.querySelector('#trophy-name');
  const description = document.querySelector('#trophy-description');
  const next = document.querySelector('#trophy-next');
  if (!section || !coin || !name || !description || !next) return;

  section.hidden = !rewardUnlocked;
  if (!rewardUnlocked) return;

  const tier = TROPHY_TIERS.find(item => streak >= item.days);
  const currentName = tier ? tier.name : 'White starting marker';
  const currentClass = tier ? tier.className : 'white';
  coin.classList.remove('coin--white', 'coin--bronze', 'coin--silver', 'coin--gold', 'coin--diamond', 'coin--opal', 'coin--small', 'coin--large');
  coin.classList.add('coin--' + currentClass);
  coin.classList.add(trophySettings.effort && Number(trophySettings.effort) >= 4 ? 'coin--large' : 'coin--small');

  name.textContent = currentName;
  const goalNote = trophySettings.goal ? ' Your goal: ' + trophySettings.goal : '';
  const effortNote = trophySettings.effort
    ? ' Your self-rated effort: ' + trophySettings.effort + ' out of 5; trophy size reflects this estimate.'
    : ' Choose your own 1–5 effort estimate; trophy size reflects only your estimate.';
  if (tier) {
    description.textContent = 'Current streak: ' + streak + ' consecutive days with at least one completed task each day. Streaks measure days, not the amount or quality of work.' + goalNote + effortNote;
    const nextTier = TROPHY_TIERS.slice().reverse().find(item => item.days > streak);
    next.textContent = nextTier
      ? 'Next: ' + nextTier.name + ' at ' + nextTier.days + ' consecutive days.'
      : 'Opal is the highest tier, earned at 60 consecutive days.';
  } else {
    description.textContent = 'Current streak: ' + streak + ' consecutive days with at least one completed task each day. Streaks measure days, not the amount or quality of work. The white marker is a starting marker, not an earned trophy.' + goalNote + effortNote;
    next.textContent = 'First trophy: Bronze at 3 consecutive days.';
  }
}

function initTrophy() {
  const section = document.querySelector('#trophy-section');
  const goalInput = document.querySelector('#trophy-goal');
  const effortInput = document.querySelector('#trophy-effort');
  const saveButton = document.querySelector('#trophy-save');
  const status = document.querySelector('#trophy-message');
  if (!section || !goalInput || !effortInput || !saveButton || !status) return;

  goalInput.maxLength = 120;
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.trophy);
    if (raw) {
      const saved = JSON.parse(raw);
      if (saved && typeof saved === 'object') {
        if (typeof saved.goal === 'string' && saved.goal.length <= 120) {
          trophySettings.goal = saved.goal;
          goalInput.value = saved.goal;
        }
        if (['1', '2', '3', '4', '5'].includes(String(saved.effort))) {
          trophySettings.effort = String(saved.effort);
          effortInput.value = trophySettings.effort;
        }
        if ((saved.goal !== undefined && typeof saved.goal !== 'string') || (saved.goal && saved.goal.length > 120) || (saved.effort !== undefined && !['1', '2', '3', '4', '5'].includes(String(saved.effort)))) {
          status.textContent = 'Some saved trophy settings were invalid. Review them and save again.';
        }
      } else {
        status.textContent = 'Saved trophy settings were invalid. Review them and save again.';
      }
    }
  } catch {
    status.textContent = 'Trophy settings could not be read from this browser. You can enter them again and save.';
  }

  saveButton.addEventListener('click', () => {
    const goal = goalInput.value.trim();
    const effort = effortInput.value;
    if (goal.length > 120) {
      status.textContent = 'Keep your goal to 120 characters or fewer.';
      return;
    }
    if (!['1', '2', '3', '4', '5'].includes(effort)) {
      status.textContent = 'Choose an effort estimate from 1 to 5.';
      return;
    }
    const settings = { goal, effort };
    if (!storage.set(STORAGE_KEYS.trophy, JSON.stringify(settings))) {
      status.textContent = 'Trophy settings could not be saved in this browser. Check its storage settings and try again.';
      return;
    }
    trophySettings = settings;
    status.textContent = 'Goal and effort estimate saved on this device.';
    updateStreak();
  });
}

function updateRewardLink() {
  const link = document.querySelector('#music-reward');
  if (!link) return;
  if (rewardUnlocked && savedMusicUrl) {
    link.href = savedMusicUrl;
    link.hidden = false;
  } else {
    link.hidden = true;
    link.removeAttribute('href');
  }
}

function updateTimes() {
  const now = Date.now();
  for (const el of document.querySelectorAll('.task')) {
    const task = tasks.find(item => String(item.id) === el.dataset.id);
    if (!task) continue;
    const start = Date.parse(task.created_at);
    const due = Date.parse(task.deadline);
    const end = task.completed_at ? Date.parse(task.completed_at) : now;
    el.querySelector('.elapsed').textContent = (task.completed_at ? 'Time taken: ' : 'Running since added: ') + duration(end - start);
    const line = el.querySelector('.deadline-line');
    line.classList.remove('late');
    if (task.completed_at) {
      const late = end > due;
      line.textContent = late ? 'Completed ' + duration(end - due) + ' after deadline' : 'Completed ' + duration(due - end) + ' before deadline';
      line.classList.toggle('late', late);
    } else {
      const left = due - now;
      line.textContent = left >= 0 ? 'Time left: ' + duration(left) : 'Overdue by: ' + duration(-left);
      line.classList.toggle('late', left < 0);
    }
  }
}

const REMINDER_TONES = {
  'soft-chime': { type: 'sine', notes: [660] },
  'double-chime': { type: 'sine', notes: [784, 988], gap: 0.18 },
  'rising-notes': { type: 'triangle', notes: [523, 659, 784], gap: 0.16 },
  'gentle-pulse': { type: 'sine', notes: [440, 440], gap: 0.28 },
  'bright-bell': { type: 'triangle', notes: [1047, 784], gap: 0.2 }
};
let reminderAudioContext = null;
let lastReminderSoundAt = 0;
const firedReminders = new Set((() => {
  try {
    const saved = JSON.parse(storage.get(STORAGE_KEYS.reminderFired) || '[]');
    return Array.isArray(saved) ? saved.filter(item => typeof item === 'string').slice(-300) : [];
  } catch { return []; }
})());

function reminderFingerprint(task) {
  return String(task.id) + '|' + String(task.deadline);
}

function rememberReminder(key) {
  firedReminders.add(key);
  if (firedReminders.size > 300) firedReminders.delete(firedReminders.values().next().value);
  storage.set(STORAGE_KEYS.reminderFired, JSON.stringify([...firedReminders]));
}

function addReminderNotice(task) {
  const region = document.querySelector('#reminder-region');
  if (!region) return;
  const notice = node('article', 'reminder-notice');
  notice.setAttribute('role', 'status');
  const copy = node('p', '', 'Deadline reached: ' + task.title);
  const dismiss = node('button', 'reminder-dismiss', 'Dismiss');
  dismiss.type = 'button';
  dismiss.setAttribute('aria-label', 'Dismiss deadline reminder for ' + task.title);
  dismiss.addEventListener('click', () => notice.remove());
  notice.append(copy, dismiss);
  region.append(notice);
}

function checkDueReminders() {
  if (!document.querySelector('#reminders-enabled')?.checked || document.querySelector('#app-content')?.hidden) return;
  const now = Date.now();
  for (const task of tasks) {
    const due = Date.parse(task.deadline);
    if (task.completed_at || !Number.isFinite(due) || due > now) continue;
    const key = reminderFingerprint(task);
    if (firedReminders.has(key)) continue;
    rememberReminder(key);
    addReminderNotice(task);
    // Keep one audio burst for several tasks due at once; every task still gets its own banner.
    if (now - lastReminderSoundAt >= 1200) {
      lastReminderSoundAt = now;
      playReminderTone(storage.get(STORAGE_KEYS.reminderTone) || 'soft-chime').then(played => {
        if (!played) showSettingsMessage('The in-app reminder appeared, but this browser did not allow its sound. Open Settings and tap Preview sound to test audio playback.');
      });
    }
  }
}

async function playReminderTone(toneName) {
  try {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return false;
    if (!reminderAudioContext || reminderAudioContext.state === 'closed') reminderAudioContext = new AudioContextClass();
    if (reminderAudioContext.state !== 'running') await reminderAudioContext.resume();
    if (reminderAudioContext.state !== 'running') return false;
    const context = reminderAudioContext;
    const tone = REMINDER_TONES[toneName] || REMINDER_TONES['soft-chime'];
    const gap = tone.gap || 0;
    tone.notes.forEach((frequency, index) => {
      const start = context.currentTime + index * gap;
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.type = tone.type;
      oscillator.frequency.setValueAtTime(frequency, start);
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.075, start + 0.018);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.2);
      oscillator.connect(gain);
      gain.connect(context.destination);
      oscillator.start(start);
      oscillator.stop(start + 0.21);
    });
    return true;
  } catch { return false; }
}

function clearReminderNotices() {
  document.querySelector('#reminder-region')?.replaceChildren();
}

function playCompletionTone() {
  try {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return;
    const context = new AudioContextClass();
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.type = 'sine';
    oscillator.frequency.setValueAtTime(880, context.currentTime);
    gain.gain.setValueAtTime(0.0001, context.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.12, context.currentTime + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.22);
    oscillator.connect(gain);
    gain.connect(context.destination);
    oscillator.start();
    oscillator.stop(context.currentTime + 0.23);
    oscillator.addEventListener('ended', () => { context.close().catch(() => {}); }, { once: true });
  } catch { /* Audio is optional and may be blocked by the browser. */ }
}

