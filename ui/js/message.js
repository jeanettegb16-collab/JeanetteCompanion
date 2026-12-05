// One object URL per immutable object per unlocked session, including concurrent readers.
export function artworkCache(request, signal) {
  const pending = new Map(), urls = new Set();
  signal.addEventListener('abort', () => { urls.forEach(url => URL.revokeObjectURL(url)); urls.clear(); pending.clear(); }, {once: true});
  return digest => {
    if (!/^[a-f0-9]{64}$/.test(digest) || signal.aborted) return Promise.reject(new Error('No artwork'));
    if (!pending.has(digest)) pending.set(digest, request(`/api/artwork/${digest}`, {signal, raster: true}).then(blob => {
      signal.throwIfAborted();
      const url = URL.createObjectURL(blob); urls.add(url); return url;
    }).catch(error => { pending.delete(digest); throw error; }));
    return pending.get(digest);
  };
}

function avatar(name, digest, load) {
  const frame = document.createElement('span'); frame.className = 'avatar'; frame.ariaHidden = 'true';
  frame.textContent = Array.from(name.trim()).slice(0, 2).join('').toUpperCase() || '·';
  if (digest) load(digest).then(url => {
    if (!frame.isConnected) return;
    const img = new Image(); img.alt = ''; img.onerror = () => img.remove(); img.src = url; frame.append(img);
  }).catch(() => {}); // Initials remain visible when a saved object is missing.
  return frame;
}

export function message(role, text, speaker, digest, load, timestamp) {
  const article = document.createElement('article'); article.className = `message ${role}`;
  const header = document.createElement('h2'); header.textContent = speaker;
  if (role === 'user' || role === 'bot') {
    article.append(avatar(speaker, digest, load));
    const copy = document.createElement('button'); copy.type = 'button'; copy.className = 'message-copy';
    copy.textContent = 'Copy'; copy.setAttribute('aria-label', `Copy message from ${speaker}`);
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(text); copy.textContent = 'Copied'; }
      catch { copy.textContent = 'Select text to copy'; }
    };
    header.append(copy);
    if (timestamp) { const time = document.createElement('time'); time.dateTime = timestamp; time.textContent = timestamp; header.append(time); }
  }
  const content = document.createElement('p');
  String(text).split(/(\*[^*\n]+\*)/g).forEach((part, index) => {
    if (index % 2) { const em = document.createElement('em'); em.textContent = part.slice(1, -1); content.append(em); }
    else content.append(part);
  });
  article.append(header, content); return article;
}
