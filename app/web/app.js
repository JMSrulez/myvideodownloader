async function createJob(url) {
  const res = await fetch('/api/jobs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
  });
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body.detail || 'Erreur inconnue');
  }
  return body;
}

async function getJob(jobId) {
  const res = await fetch(`/api/jobs/${jobId}`);
  const body = await res.json();
  if (!res.ok) {
    throw new Error(body.detail || 'Erreur inconnue');
  }
  return body;
}

function formatDuration(seconds) {
  if (seconds == null) return '';
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}m ${s}s`;
}

function setVisible(el, visible) {
  if (visible) el.classList.remove('hidden');
  else el.classList.add('hidden');
}

function setError(msg) {
  const error = document.getElementById('error');
  error.textContent = msg;
  setVisible(error, true);
}

function clearError() {
  const error = document.getElementById('error');
  error.textContent = '';
  setVisible(error, false);
}

function renderJob(job) {
  const meta = document.getElementById('meta');
  setVisible(meta, true);

  const title = document.getElementById('title');
  const duration = document.getElementById('duration');
  const thumb = document.getElementById('thumb');
  const status = document.getElementById('status');
  const bar = document.getElementById('bar');
  const links = document.getElementById('links');

  title.textContent = job.title || '';
  duration.textContent = job.duration_seconds ? `Durée: ${formatDuration(job.duration_seconds)}` : '';
  if (job.thumbnail_url) {
    thumb.src = job.thumbnail_url;
    thumb.alt = job.title || '';
    thumb.style.display = 'block';
  } else {
    thumb.style.display = 'none';
  }

  const stage = job.progress?.stage || job.status;
  status.textContent = `Statut: ${job.status} (${stage})`;

  const percent = job.progress?.percent;
  if (percent != null) {
    bar.style.width = `${Math.max(0, Math.min(100, percent))}%`;
  } else {
    bar.style.width = job.status === 'finished' ? '100%' : '8%';
  }

  links.innerHTML = '';
  if (job.status === 'finished' && Array.isArray(job.outputs)) {
    for (const out of job.outputs) {
      const a = document.createElement('a');
      a.href = `/api/jobs/${job.id}/download?file=${encodeURIComponent(out.filename)}`;
      a.textContent = `Télécharger: ${out.filename}`;
      a.className = 'link';
      links.appendChild(a);
    }
  }

  if (job.status === 'failed') {
    setError(job.error || 'Échec du téléchargement');
  }
}

async function pollJob(jobId) {
  while (true) {
    const job = await getJob(jobId);
    renderJob(job);
    if (job.status === 'finished' || job.status === 'failed' || job.status === 'expired') {
      return;
    }
    await new Promise((r) => setTimeout(r, 900));
  }
}

document.getElementById('form').addEventListener('submit', async (e) => {
  e.preventDefault();
  clearError();

  const url = document.getElementById('url').value.trim();
  if (!url) return;

  document.getElementById('links').innerHTML = '';
  document.getElementById('bar').style.width = '0%';

  try {
    const job = await createJob(url);
    renderJob(job);
    await pollJob(job.id);
  } catch (err) {
    setError(err.message || String(err));
  }
});
