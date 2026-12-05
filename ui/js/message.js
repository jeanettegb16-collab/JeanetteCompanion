const segmenter = Intl.Segmenter ? new Intl.Segmenter(undefined, {granularity: 'grapheme'}) : null;

// Active leases pin a URL. Released entries form a bounded, reusable LRU.
export function artworkCache(request, signal) {
  const items = new Map();
  function remove(key, entry) {
    if (items.get(key) !== entry) return;
    items.delete(key);
    if (entry.url) URL.revokeObjectURL(entry.url);
  }
  function trim() {
    const idle = [...items].filter(([, item]) => !item.refs && item.url).sort((a, b) => a[1].used - b[1].used);
    let bytes = idle.reduce((total, [, item]) => total + item.size, 0);
    while (idle.length > 12 || bytes > 24 * 1024 * 1024) {
      const [key, entry] = idle.shift(); bytes -= entry.size; remove(key, entry);
    }
  }
  signal.addEventListener('abort', () => { for (const [key, entry] of items) remove(key, entry); }, {once: true});
  return digest => {
    if (!/^[a-f0-9]{64}$/.test(digest) || signal.aborted) return {url: Promise.reject(new Error('No artwork')), release() {}};
    let entry = items.get(digest);
    if (!entry) {
      entry = {refs: 0, used: performance.now()};
      items.set(digest, entry);
      entry.pending = request(`/api/artwork/${digest}`, {signal, raster: true}).then(blob => {
        signal.throwIfAborted();
        entry.url = URL.createObjectURL(blob); entry.size = blob.size; trim();
        return entry.url;
      }).catch(error => { remove(digest, entry); throw error; });
    }
    entry.refs++; let released = false;
    return {url: entry.pending, release() {
      if (released) return;
      released = true; entry.refs--; entry.used = performance.now(); trim();
    }};
  };
}

export function applyFraming(img, framing) {
  const clamp = (value, low, high, fallback) => Number.isFinite(value) ? Math.max(low, Math.min(high, value)) : fallback;
  const position = `${clamp(framing?.x, 0, 100, 50)}% ${clamp(framing?.y, 0, 100, 50)}%`;
  img.style.objectFit = ['cover', 'contain'].includes(framing?.fit) ? framing.fit : '';
  img.style.objectPosition = img.style.transformOrigin = position;
  const zoom = clamp(framing?.zoom, 100, 300, 100);
  img.style.transform = zoom === 100 ? '' : `scale(${zoom / 100})`;
  const ratios = {'1:1': '1 / 1', '3:4': '3 / 4', '4:3': '4 / 3', '16:9': '16 / 9'};
  return Object.hasOwn(ratios, framing?.aspect) ? ratios[framing.aspect] : '';
}

function avatar(name, digest, load, framing, disposers) {
  const frame = document.createElement('span'); frame.className = 'avatar'; frame.ariaHidden = 'true';
  const letters = segmenter ? Array.from(segmenter.segment(name.trim()), item => item.segment) : Array.from(name.trim());
  frame.textContent = letters.slice(0, 2).join('').toUpperCase() || '·';
  if (digest) {
    const lease = load(digest); let disposed = false;
    disposers.push(() => { disposed = true; lease.release(); });
    lease.url.then(url => {
      if (disposed || !frame.isConnected) return;
      const img = new Image(); img.alt = ''; img.onerror = () => img.remove();
      applyFraming(img, framing); img.src = url; frame.append(img);
    }).catch(() => {});
  }
  return frame;
}

export function message(role, text, speaker, digest, load, timestamp, framing) {
  const article = document.createElement('article'); article.className = `message ${role}`;
  const disposers = [];
  article.releaseArtwork = () => disposers.splice(0).forEach(dispose => dispose());
  const header = document.createElement('h2'); header.textContent = speaker;
  if (role === 'user' || role === 'bot') {
    article.append(avatar(speaker, digest, load, framing, disposers));
    const copy = document.createElement('button'); copy.type = 'button'; copy.className = 'message-copy';
    copy.textContent = 'Copy'; copy.setAttribute('aria-label', `Copy message from ${speaker}`);
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(text); copy.textContent = 'Copied'; }
      catch { copy.textContent = 'Select text to copy'; }
    };
    header.append(copy);
    if (timestamp) {
      const time = document.createElement('time'); time.dateTime = timestamp;
      time.textContent = `${timestamp.slice(0, 10)} ${timestamp.slice(11, 19)}Z`; header.append(time);
    }
  }
  const content = document.createElement('p');
  String(text).split(/(\*[^*\n]+\*)/g).forEach((part, index) => {
    if (index % 2) { const em = document.createElement('em'); em.textContent = part.slice(1, -1); content.append(em); }
    else content.append(part);
  });
  article.append(header, content); return article;
}
