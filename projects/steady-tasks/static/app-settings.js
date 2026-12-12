function validImageDataUrl(value) {
  return typeof value === 'string' && /^data:image\/(?:jpeg|png|webp);base64,/i.test(value);
}

function applyBackground(dataUrl) {
  if (!validImageDataUrl(dataUrl)) return false;
  document.body.style.backgroundImage = `url("${dataUrl}")`;
  document.body.style.backgroundAttachment = 'fixed';
  document.body.style.backgroundSize = 'cover';
  document.body.style.backgroundPosition = 'center';
  return true;
}

function clearBackground() {
  if (!storage.remove(STORAGE_KEYS.background)) {
    showSettingsMessage('Could not clear the saved background in this browser.');
    return;
  }
  document.body.style.backgroundImage = '';
  document.body.style.backgroundAttachment = '';
  document.body.style.backgroundSize = '';
  document.body.style.backgroundPosition = '';
  showSettingsMessage('Background cleared.');
}

function validMusicUrl(value) {
  try {
    const url = new URL(value);
    const hosts = new Set(['open.spotify.com', 'soundcloud.com', 'www.soundcloud.com', 'audiomack.com', 'www.audiomack.com']);
    return url.protocol === 'https:' && !url.username && !url.password && hosts.has(url.hostname.toLowerCase()) ? url.href : null;
  } catch { return null; }
}

function updateTheme(theme, persist = true) {
  const safeTheme = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = safeTheme;
  const toggle = document.querySelector('#theme-toggle');
  if (toggle) toggle.setAttribute('aria-pressed', String(safeTheme === 'dark'));
  if (persist && !storage.set(STORAGE_KEYS.theme, safeTheme)) showSettingsMessage('Theme changed, but could not be saved in this browser.');
}

function initSettings() {
  const openButton = document.querySelector('#settings-open');
  const closeButton = document.querySelector('#settings-close');
  const panel = document.querySelector('#settings-panel');
  const themeToggle = document.querySelector('#theme-toggle');
  const backgroundFile = document.querySelector('#background-file');
  const backgroundClear = document.querySelector('#background-clear');
  const toneEnabled = document.querySelector('#tone-enabled');
  const musicInput = document.querySelector('#music-url');
  const musicSave = document.querySelector('#music-save');
  const musicClear = document.querySelector('#music-clear');

  updateTheme(storage.get(STORAGE_KEYS.theme) || document.documentElement.dataset.theme || 'dark', false);
  const savedBackground = storage.get(STORAGE_KEYS.background);
  if (validImageDataUrl(savedBackground)) applyBackground(savedBackground);
  if (toneEnabled) toneEnabled.checked = storage.get(STORAGE_KEYS.tone) === 'true';
  savedMusicUrl = validMusicUrl(storage.get(STORAGE_KEYS.music) || '') || '';
  if (musicInput) musicInput.value = savedMusicUrl;
  updateRewardLink();

  if (panel) panel.hidden = true;
  if (openButton) {
    openButton.setAttribute('aria-expanded', 'false');
    openButton.addEventListener('click', () => {
      if (!panel) return;
      panel.hidden = false;
      openButton.setAttribute('aria-expanded', 'true');
      (closeButton || panel.querySelector('button, input, a, [tabindex]:not([tabindex="-1"])'))?.focus();
    });
  }
  const closeSettings = () => {
    if (!panel) return;
    panel.hidden = true;
    if (openButton) {
      openButton.setAttribute('aria-expanded', 'false');
      openButton.focus();
    }
  };
  if (closeButton) closeButton.addEventListener('click', closeSettings);
  if (panel) panel.addEventListener('keydown', event => {
    if (event.key === 'Escape') closeSettings();
  });

  if (themeToggle) themeToggle.addEventListener('click', () => {
    updateTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  });

  if (backgroundFile) backgroundFile.addEventListener('change', () => {
    const file = backgroundFile.files && backgroundFile.files[0];
    backgroundFile.value = '';
    if (!file) return;
    if (file.size > 1024 * 1024) {
      showSettingsMessage('Choose an image no larger than 1 MiB.');
      return;
    }
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      showSettingsMessage('Use a JPEG, PNG, or WebP image.');
      return;
    }
    const reader = new FileReader();
    reader.onerror = () => showSettingsMessage('Could not read that image.');
    reader.onload = () => {
      const result = String(reader.result || '');
      if (!validImageDataUrl(result)) {
        showSettingsMessage('That image could not be loaded.');
        return;
      }
      if (!storage.set(STORAGE_KEYS.background, result)) {
        showSettingsMessage('Could not save the image in this browser.');
        return;
      }
      applyBackground(result);
      showSettingsMessage('Background saved.');
    };
    try { reader.readAsDataURL(file); } catch { showSettingsMessage('Could not read that image.'); }
  });
  if (backgroundClear) backgroundClear.addEventListener('click', clearBackground);

  if (toneEnabled) toneEnabled.addEventListener('change', () => {
    if (!storage.set(STORAGE_KEYS.tone, String(toneEnabled.checked))) {
      showSettingsMessage('Tone setting changed, but could not be saved in this browser.');
    } else showSettingsMessage(toneEnabled.checked ? 'Completion tone enabled.' : 'Completion tone disabled.');
  });

  if (musicSave) musicSave.addEventListener('click', () => {
    const inputValue = musicInput ? musicInput.value.trim() : '';
    const safeUrl = validMusicUrl(inputValue);
    if (!safeUrl) {
      showSettingsMessage('Enter an HTTPS link from Spotify, SoundCloud, or Audiomack.');
      return;
    }
    if (!storage.set(STORAGE_KEYS.music, safeUrl)) {
      showSettingsMessage('Could not save the music link in this browser.');
      return;
    }
    savedMusicUrl = safeUrl;
    if (musicInput) musicInput.value = safeUrl;
    updateRewardLink();
    showSettingsMessage('Music reward link saved. It will not play automatically.');
  });
  if (musicClear) musicClear.addEventListener('click', () => {
    if (!storage.remove(STORAGE_KEYS.music)) {
      showSettingsMessage('Could not clear the music link in this browser.');
      return;
    }
    savedMusicUrl = '';
    if (musicInput) musicInput.value = '';
    updateRewardLink();
    showSettingsMessage('Music reward link cleared.');
  });
}


// Initialise settings independently of the task-list rendering script.
initSettings();
