async function readResponseBody(res) {
  const text = await res.text();
  if (!text) return { json: null, text: '' };

  try {
    return { json: JSON.parse(text), text };
  } catch {
    return { json: null, text };
  }
}

const apiErrorKeys = new Map([
  ['Unsupported URL', 'unsupportedUrl'],
  ['Only Vimeo, YouTube, X and LinkedIn URLs are supported for now', 'supportedSites'],
  ['Internal server error', 'serverError'],
  ['job not found', 'jobNotFound'],
  ['Missing format for native mode', 'missingNativeFormat'],
]);

class InterfaceError extends Error {
  constructor(key, values) {
    super(translate(key, values));
    this.key = key;
    this.values = values;
  }
}

function errorFromResponse(res, body) {
  const detail = body?.json?.detail;
  const key = apiErrorKeys.get(detail);
  if (key) return new InterfaceError(key);
  const message = typeof detail === 'string' && detail.trim()
    ? detail
    : `${res.status} ${res.statusText}`.trim();
  return new InterfaceError('requestError', { detail: message });
}

async function apiPostJson(path, payload) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const body = await readResponseBody(res);
  if (!res.ok) throw errorFromResponse(res, body);
  if (!body.json) throw new InterfaceError('invalidResponse');
  return body.json;
}

async function createGenericJob(url) {
  return apiPostJson('/api/jobs', { url });
}

async function probeYoutube(url) {
  return apiPostJson('/api/youtube/probe', { url });
}

async function listYoutube(url, filter = '10', limit = null) {
  return apiPostJson('/api/youtube/list', { url, filter, limit });
}

async function createYoutubeJob(payload) {
  return apiPostJson('/api/youtube/jobs', payload);
}

async function getJob(jobId) {
  const res = await fetch(`/api/jobs/${jobId}`);
  const body = await readResponseBody(res);
  if (!res.ok) throw errorFromResponse(res, body);
  if (!body.json) throw new InterfaceError('invalidResponse');
  return body.json;
}

function formatDuration(seconds) {
  if (seconds == null) return '';
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}m ${s}s`;
}

function setVisible(el, visible) {
  if (visible) el.classList.remove('hidden');
  else el.classList.add('hidden');
}

function setError(els, error) {
  if (!(error instanceof InterfaceError)) {
    error = new InterfaceError('requestError', { detail: error.message || String(error) });
  }
  setMessage(els.error, error.key, error.values);
  setVisible(els.error, true);
}

function clearError(els) {
  clearMessage(els.error);
  setVisible(els.error, false);
}

function clearLinks(els) {
  els.links.innerHTML = '';
}

function resetProgress(els) {
  els.bar.style.width = '0%';
}

function renderMeta(meta, els) {
  setVisible(els.meta, true);
  els.title.textContent = meta.title || '';
  if (meta.duration_seconds != null) {
    setMessage(els.duration, 'duration', { value: formatDuration(meta.duration_seconds) });
  } else {
    clearMessage(els.duration);
  }
  if (meta.thumbnail_url) {
    els.thumb.src = meta.thumbnail_url;
    els.thumb.alt = meta.title || '';
    els.thumb.style.display = 'block';
  } else {
    els.thumb.style.display = 'none';
  }
}

function renderJob(job, els) {
  renderMeta(job, els);
  const stage = job.progress?.stage || job.status;
  setMessage(els.status, stage === job.status ? 'status' : 'statusWithStage', { status: job.status, stage });

  const percent = job.progress?.percent;
  if (percent != null) {
    els.bar.style.width = `${Math.max(0, Math.min(100, percent))}%`;
  } else {
    els.bar.style.width = job.status === 'finished' ? '100%' : '8%';
  }

  els.links.innerHTML = '';
  if (job.status === 'finished' && Array.isArray(job.outputs)) {
    for (const out of job.outputs) {
      const a = document.createElement('a');
      a.href = `/api/jobs/${job.id}/download?file=${encodeURIComponent(out.filename)}`;
      setMessage(a, 'downloadFile', { filename: out.filename });
      a.className = 'link';
      els.links.appendChild(a);
    }
  }

  if (job.status === 'failed') {
    setError(els, job.error
      ? new InterfaceError('downloadError', { detail: job.error })
      : new InterfaceError('downloadFailed'));
  }
}

async function pollJob(jobId, els) {
  while (true) {
    const job = await getJob(jobId);
    renderJob(job, els);
    if (job.status === 'finished' || job.status === 'failed' || job.status === 'expired') {
      return;
    }
    await new Promise((r) => setTimeout(r, 900));
  }
}

function buildGeneralEls() {
  return {
    meta: document.getElementById('meta'),
    title: document.getElementById('title'),
    duration: document.getElementById('duration'),
    thumb: document.getElementById('thumb'),
    status: document.getElementById('status'),
    bar: document.getElementById('bar'),
    links: document.getElementById('links'),
    error: document.getElementById('error'),
  };
}

function buildYoutubeEls() {
  return {
    meta: document.getElementById('yt-meta'),
    title: document.getElementById('yt-title'),
    duration: document.getElementById('yt-duration'),
    thumb: document.getElementById('yt-thumb'),
    status: document.getElementById('yt-status'),
    bar: document.getElementById('yt-bar'),
    links: document.getElementById('yt-links'),
    error: document.getElementById('yt-error'),
  };
}

function initTabs() {
  const tabGeneral = document.getElementById('tab-general');
  const tabYoutube = document.getElementById('tab-youtube');
  const panelGeneral = document.getElementById('panel-general');
  const panelYoutube = document.getElementById('panel-youtube');

  function activate(which) {
    const isGeneral = which === 'general';
    tabGeneral.classList.toggle('active', isGeneral);
    tabYoutube.classList.toggle('active', !isGeneral);
    setVisible(panelGeneral, isGeneral);
    setVisible(panelYoutube, !isGeneral);
    document.body.classList.toggle('youtube-mode', !isGeneral);
  }

  tabGeneral.addEventListener('click', () => activate('general'));
  tabYoutube.addEventListener('click', () => activate('youtube'));
}

function formatLabel(f) {
  const parts = [];
  parts.push(f.format_id);
  if (f.ext) parts.push(f.ext);
  if (f.resolution) parts.push(f.resolution);
  if (f.fps) parts.push(`${f.fps}fps`);
  if (f.vcodec && f.vcodec !== 'none') parts.push(f.vcodec);
  if (f.acodec && f.acodec !== 'none') parts.push(f.acodec);
  if (f.format_note) parts.push(f.format_note);
  return parts.join(' • ');
}

function initGeneral() {
  const els = buildGeneralEls();
  const form = document.getElementById('form');
  const urlInput = document.getElementById('url');

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearError(els);
    clearLinks(els);
    resetProgress(els);

    const url = urlInput.value.trim();
    if (!url) return;

    try {
      const job = await createGenericJob(url);
      renderJob(job, els);
      await pollJob(job.id, els);
    } catch (err) {
      setError(els, err);
    }
  });
}

function initYoutube() {
  const els = buildYoutubeEls();

  const form = document.getElementById('yt-form');
  const urlInput = document.getElementById('yt-url');
  const analyzeBtn = document.getElementById('yt-analyze');
  const modeSel = document.getElementById('yt-mode');
  const nativeRow = document.getElementById('yt-native-row');
  const formatSel = document.getElementById('yt-format');
  const countRow = document.getElementById('yt-count-row');
  const countInput = document.getElementById('yt-count');

  const playlistRow = document.getElementById('yt-playlist-row');
  const playlistList = document.getElementById('yt-playlist-list');
  const selectAllBtn = document.getElementById('yt-select-all');
  const selectNoneBtn = document.getElementById('yt-select-none');
  const playlistFilterSel = document.getElementById('yt-playlist-filter');
  const selectedCountEl = document.getElementById('yt-selected-count');

  let lastProbeUrl = null;
  let lastProbe = null;
  let formatsById = new Map();
  let playlistEntries = [];
  let playlistLoading = false;

  const nativeOption = modeSel.querySelector('option[value="native"]');

  function getSelectedPlaylistUrls() {
    const urls = [];
    const inputs = playlistList.querySelectorAll('input[type="checkbox"]');
    for (const cb of inputs) {
      if (cb.checked && cb.dataset.url) urls.push(cb.dataset.url);
    }
    return urls;
  }

  function updateSelectedCount() {
    if (!selectedCountEl) return;
    if (!lastProbe?.is_playlist) {
      clearMessage(selectedCountEl);
      setVisible(selectedCountEl, false);
      return;
    }

    const total = playlistList.querySelectorAll('input[type="checkbox"]').length;
    const selected = getSelectedPlaylistUrls().length;
    if (total === 0) {
      clearMessage(selectedCountEl);
      setVisible(selectedCountEl, false);
      return;
    }
    setMessage(selectedCountEl, 'selected', { count: selected });
    setVisible(selectedCountEl, true);
  }

  function setAllPlaylistChecks(checked) {
    const inputs = playlistList.querySelectorAll('input[type="checkbox"]');
    for (const cb of inputs) cb.checked = checked;
    updateSelectedCount();
  }

  function renderPlaylist(entries) {
    playlistList.innerHTML = '';
    if (!Array.isArray(entries) || entries.length === 0) return;

    for (const e of entries) {
      const wrapper = document.createElement('div');
      wrapper.className = 'playlist-item';

      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = true;
      cb.dataset.url = e.url;
      cb.addEventListener('change', updateSelectedCount);

      const info = document.createElement('div');

      const title = document.createElement('div');
      title.className = 'playlist-title';
      title.textContent = e.title || e.id || e.url;

      const sub = document.createElement('div');
      sub.className = 'playlist-sub';
      const parts = [];
      if (e.duration_seconds != null) parts.push(formatDuration(e.duration_seconds));
      if (e.url) parts.push(e.url);
      sub.textContent = parts.join(' · ');

      info.appendChild(title);
      info.appendChild(sub);

      wrapper.appendChild(cb);
      wrapper.appendChild(info);
      playlistList.appendChild(wrapper);
    }

    updateSelectedCount();
  }

  function updateModeUI() {
    const isNative = modeSel.value === 'native';
    setVisible(nativeRow, isNative && !lastProbe?.is_playlist);
  }

  function updatePlaylistUI() {
    const isPlaylist = !!lastProbe?.is_playlist;
    setVisible(playlistRow, isPlaylist);
    setVisible(countRow, isPlaylist && !playlistLoading && (!Array.isArray(playlistEntries) || playlistEntries.length === 0));

    // Native formats are only supported for single videos.
    if (nativeOption) {
      nativeOption.disabled = isPlaylist;
      if (isPlaylist && modeSel.value === 'native') modeSel.value = 'mp4';
    }
  }

  function showPlaylistMessage(key) {
    const message = document.createElement('div');
    message.className = 'muted';
    setMessage(message, key);
    playlistList.replaceChildren(message);
    updateSelectedCount();
  }

  async function refreshPlaylistList() {
    if (!lastProbe?.is_playlist) return;
    const url = urlInput.value.trim();
    if (!url) return;

    playlistEntries = [];
    playlistLoading = true;
    updatePlaylistUI();
    updateModeUI();

    const filter = playlistFilterSel?.value || '10';
    setMessage(els.status, 'listingChannel', { count: filter });
    showPlaylistMessage('listing');

    try {
      const list = await listYoutube(url, filter, null);
      playlistEntries = Array.isArray(list.entries) ? list.entries : [];
      renderPlaylist(playlistEntries);
      if (playlistEntries.length === 0) {
        showPlaylistMessage('emptyList');
      }
      setMessage(els.status, 'listReady', { count: playlistEntries.length });
    } finally {
      playlistLoading = false;
      updatePlaylistUI();
      updateModeUI();
    }
  }

  async function doProbe() {
    const url = urlInput.value.trim();
    if (!url) return null;

    // Cache: if we already probed this URL, avoid re-probing.
    // But for playlists/channels we still want to refresh the list
    // when the user changes the count preset.
    if (lastProbe && lastProbeUrl === url) {
      renderMeta(lastProbe, els);
      updatePlaylistUI();
      updateModeUI();
      if (lastProbe.is_playlist) {
        await refreshPlaylistList();
      }
      return lastProbe;
    }

    clearError(els);
    setMessage(els.status, 'analyzing');
    const probe = await probeYoutube(url);
    lastProbeUrl = url;
    lastProbe = probe;

    playlistEntries = [];
    playlistLoading = false;
    playlistList.innerHTML = '';

    renderMeta(probe, els);
    clearLinks(els);
    resetProgress(els);

    // Populate formats (video URLs only)
    formatSel.innerHTML = '';
    formatsById = new Map();
    if (Array.isArray(probe.formats)) {
      for (const f of probe.formats) {
        // Only show video formats here; audio-only is handled by MP3 mode.
        if (f.vcodec === 'none') continue;
        const opt = document.createElement('option');
        opt.value = f.format_id;
        opt.textContent = formatLabel(f);
        formatSel.appendChild(opt);
        formatsById.set(f.format_id, f);
      }
    }

    updatePlaylistUI();
    updateModeUI();

    if (probe.is_playlist) {
      await refreshPlaylistList();
    } else {
      setMessage(els.status, 'ready');
    }

    return probe;
  }

  analyzeBtn.addEventListener('click', async () => {
    try {
      await doProbe();
    } catch (err) {
      setError(els, err);
    }
  });

  // Only list/probe when the user explicitly clicks "Analyser" (or submits "Télécharger").
  // Changing the count preset just changes what the next analysis will do.

  if (selectAllBtn) {
    selectAllBtn.addEventListener('click', () => setAllPlaylistChecks(true));
  }
  if (selectNoneBtn) {
    selectNoneBtn.addEventListener('click', () => setAllPlaylistChecks(false));
  }

  modeSel.addEventListener('change', updateModeUI);
  updateModeUI();

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    clearError(els);
    clearLinks(els);
    resetProgress(els);

    const url = urlInput.value.trim();
    if (!url) return;

    try {
      const probe = await doProbe();
      if (!probe) return;

      const payload = {
        url,
        mode: modeSel.value,
        format: null,
        max_videos: null,
        urls: null,
      };

      if (payload.mode === 'native') {
        const formatId = formatSel.value || null;
        if (formatId) {
          const f = formatsById.get(formatId);
          // If this is a video-only format, auto-pair it with bestaudio.
          if (f && f.vcodec !== 'none' && (!f.acodec || f.acodec === 'none')) {
            payload.format = `${formatId}+bestaudio/best`;
          } else {
            payload.format = formatId;
          }
        }
      }
      if (probe.is_playlist) {
        if (payload.mode === 'native') {
          throw new InterfaceError('nativeSingle');
        }

        const selected = getSelectedPlaylistUrls();
        if (selected.length > 0) {
          payload.urls = selected;
        } else {
          const n = parseInt(countInput.value, 10);
          if (!Number.isNaN(n) && n > 0) payload.max_videos = n;
        }
      }

      const job = await createYoutubeJob(payload);
      renderJob(job, els);
      await pollJob(job.id, els);
    } catch (err) {
      setError(els, err);
    }
  });
}

initLanguage();
initTabs();
initGeneral();
initYoutube();

