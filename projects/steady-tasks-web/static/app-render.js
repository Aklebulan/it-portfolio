function render() {
  document.querySelector('#open-count').textContent = tasks.filter(task => !task.completed_at).length;
  document.querySelector('#done-count').textContent = tasks.filter(task => task.completed_at).length;
  updateStreak();
  const visible = tasks.filter(task => (activeFilter === 'all' || (activeFilter === 'done' && task.completed_at) || (activeFilter === 'open' && !task.completed_at)) && task.title.toLowerCase().includes(search.value.trim().toLowerCase()));
  visible.sort((a, b) => sort.value === 'newest' ? Date.parse(b.created_at) - Date.parse(a.created_at) : Date.parse(a.deadline) - Date.parse(b.deadline));
  list.replaceChildren();
  document.querySelector('#empty').hidden = visible.length > 0;
  for (const task of visible) {
    const card = node('article', 'task' + (task.completed_at ? ' done' : ''));
    card.dataset.id = String(task.id);
    const check = node('input');
    check.type = 'checkbox';
    check.checked = !!task.completed_at;
    check.setAttribute('aria-label', 'Mark ' + task.title + ' ' + (task.completed_at ? 'not done' : 'done'));
    check.addEventListener('change', async () => {
      const completing = check.checked;
      try {
        showMessage('');
        await api('/api/tasks/' + task.id, 'PATCH', { completed: completing });
        if (completing) {
          rewardUnlocked = true;
          if (document.querySelector('#tone-enabled')?.checked) playCompletionTone();
        }
        await refresh();
        updateRewardLink();
      } catch (e) {
        check.checked = !check.checked;
        showMessage(e.message);
      }
    });

    const content = node('div');
    const heading = node('div', 'task-title', task.title);
    const meta = node('div', 'meta');
    const start = node('span', '', 'Started: ' + new Date(task.created_at).toLocaleString());
    const due = node('span', '', 'Deadline: ' + new Date(task.deadline).toLocaleString());
    const elapsed = node('span', 'elapsed');
    const remaining = node('span', 'deadline-line');
    meta.append(start, due, elapsed, remaining);
    content.append(heading, meta);
    const actions = node('div', 'task-actions');
    const edit = node('button', '', 'Edit');
    const remove = node('button', '', 'Delete');
    edit.type = remove.type = 'button';
    edit.addEventListener('click', async () => {
      const value = prompt('Task name:', task.title);
      if (value === null) return;
      const date = prompt('Deadline in local time (YYYY-MM-DDTHH:MM):', escapeLocalDate(new Date(task.deadline)));
      if (date === null) return;
      const parsed = new Date(date);
      if (!Number.isFinite(parsed.getTime())) { showMessage('Enter a valid local date and time.'); return; }
      try {
        showMessage('');
        await api('/api/tasks/' + task.id, 'PATCH', { title: value, deadline: parsed.toISOString() });
        await refresh();
      } catch (e) { showMessage(e.message); }
    });
    remove.addEventListener('click', async () => {
      if (!confirm('Delete this task? This cannot be undone.')) return;
      try {
        showMessage('');
        await api('/api/tasks/' + task.id, 'DELETE', {});
        await refresh();
      } catch (e) { showMessage(e.message); }
    });
    actions.append(edit, remove);
    card.append(check, content, actions);
    list.append(card);
  }
  updateTimes();
}

initTrophy();
form.addEventListener('submit', async event => {
  event.preventDefault();
  const date = new Date(deadline.value);
  if (!Number.isFinite(date.getTime()) || date <= new Date()) { showMessage('Choose a valid future deadline.'); return; }
  try {
    showMessage('');
    await api('/api/tasks', 'POST', { title: title.value, deadline: date.toISOString() });
    form.reset();
    await refresh();
    title.focus();
  } catch (error) { showMessage(error.message); }
});

document.querySelectorAll('.filter').forEach(button => button.addEventListener('click', () => {
  activeFilter = button.dataset.filter;
  document.querySelectorAll('.filter').forEach(filterButton => {
    filterButton.classList.toggle('active', filterButton === button);
    filterButton.setAttribute('aria-pressed', String(filterButton === button));
  });
  render();
}));
search.addEventListener('input', render);
sort.addEventListener('change', render);
setInterval(() => { updateTimes(); updateStreak(); checkDueReminders(); }, 1000);
function clearAccountTasks() {
  clearReminderNotices();
  tasks = [];
  rewardUnlocked = false;
  render();
  updateRewardLink();
  showMessage('');
}
window.addEventListener('steady-auth-signed-out', clearAccountTasks);
window.addEventListener('steady-auth-ready', () => {
  // Never show a previous account's in-memory rows while the new account loads.
  clearAccountTasks();
  refresh();
});
