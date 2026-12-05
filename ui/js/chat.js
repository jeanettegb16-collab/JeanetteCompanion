import {$} from './api.js';

function line(role, text, speaker) {
  const article = document.createElement('article');
  article.className = `message ${role}`;
  const title = document.createElement('h2');
  title.textContent = speaker;
  const content = document.createElement('p');
  // Roleplay emphasis only. All input, including markup, remains text.
  String(text).split(/(\*[^*\n]+\*)/g).forEach((part, index) => {
    if (index % 2) {
      const em = document.createElement('em'); em.textContent = part.slice(1, -1); content.append(em);
    } else content.append(part);
  });
  article.append(title, content);
  return article;
}

export function createChat(request, signal, {closeDrawer, onGeneration, onReply}) {
  let cards = [], personas = [], threads = [], binding, history = [], revision = 0;
  let ready = false, sending = false, loading = false, threadRead, artworkRead, artUrl;
  const on = (node, event, callback) => node.addEventListener(event, callback, {signal});
  const log = $('log'), messages = $('messages');
  const announce = text => { $('announcement').textContent = text; };
  const atBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 48;
  function end() { log.scrollTop = log.scrollHeight; $('jump').hidden = true; }
  function add(role, text, speaker = {user: 'You', bot: 'Assistant', sys: 'Console', err: 'Notice'}[role]) {
    const anchor = atBottom();
    messages.append(line(role, text, speaker));
    if (anchor) end(); else $('jump').hidden = false;
  }
  function same(view) { return !signal.aborted && view === revision; }
  const cardId = () => binding ? binding.character_id : $('character').value;
  const personaId = () => binding ? binding.persona_id : $('persona').value;
  const validBinding = () => !binding || (cards.some(c => c.id === cardId()) && personas.some(p => p.id === personaId()));
  function controls() {
    $('send').disabled = !ready || loading || sending || !validBinding();
    $('character').disabled = $('persona').disabled = Boolean(binding) || loading || sending || !ready;
    $('thread-label').textContent = binding?.thread_id ?? (loading ? 'OPENING…' : 'NEW SESSION');
    $('binding').textContent = !binding ? 'Select identities before sending.' : validBinding() ?
      `Saved identity: ${binding.character_id} / ${binding.persona_id}. This build still uses live prompt and card data.` :
      `Saved identity: ${binding.character_id} / ${binding.persona_id}. A record is missing; history is read-only.`;
    $('readout').textContent = binding ? `Character: ${cardId()} · Persona: ${personaId()} · Saved model: ${binding.model || 'not recorded'}` :
      cardId() ? `Character: ${cardId()} · Persona: ${personaId() || 'default'}` : 'Raw chat · transcript kept until this session changes';
  }
  function options(node, items, blank, current, missingLabel) {
    const opts = blank ? [new Option(blank, '')] : [];
    for (const item of items) opts.push(new Option(item.name, item.id));
    if (current && !items.some(item => item.id === current)) opts.push(new Option(missingLabel || current, current));
    node.replaceChildren(...opts);
    if (opts.some(option => option.value === current)) node.value = current;
  }
  let selection = {character: '', persona: 'default'};
  function identities() {
    options($('character'), cards, 'Raw / no character', binding?.character_id || selection.character,
      binding?.character_snapshot?.name);
    options($('persona'), personas, null, binding?.persona_id || (personas.some(p => p.id === selection.persona) ? selection.persona : ''),
      binding?.persona_snapshot?.name);
    controls();
  }
  function clearArt(text) {
    $('art').hidden = true; $('art').removeAttribute('src');
    if (artUrl) URL.revokeObjectURL(artUrl);
    artUrl = null; $('art-empty').hidden = false; $('art-empty').textContent = text;
  }
  async function showArtwork() {
    artworkRead?.abort();
    const id = cardId(), card = cards.find(c => c.id === id);
    const name = binding?.character_snapshot?.name || card?.name || id || 'No character selected';
    $('display-name').textContent = name;
    $('tagline').textContent = binding?.character_snapshot?.tagline || card?.tagline || '';
    clearArt(card?.has_background ? 'Loading artwork…' : 'No artwork configured');
    if (!card?.has_background) return;
    const controller = artworkRead = new AbortController();
    try {
      const blob = await request(`/api/characters/${encodeURIComponent(id)}/media?kind=background`,
        {signal: controller.signal, raster: true});
      if (signal.aborted || controller.signal.aborted) return;
      artUrl = URL.createObjectURL(blob);
      $('art').alt = `${name} display artwork`; $('art').src = artUrl;
      $('art').hidden = false; $('art-empty').hidden = true;
    } catch {
      if (!signal.aborted && !controller.signal.aborted) clearArt('Artwork unavailable');
    }
  }
  function list() {
    const container = $('threads'), focusedId = container.contains(document.activeElement) ? document.activeElement.dataset.thread : null;
    const buttons = threads.map(t => {
      const b = document.createElement('button');
      b.dataset.thread = t.thread_id;
      b.textContent = t.ok ? cards.find(c => c.id === t.character_id)?.name || t.character_id : 'Unreadable conversation';
      const meta = document.createElement('small');
      meta.textContent = t.ok ? `${t.message_count} messages · ${String(t.updated_at).slice(0, 10)}` : t.thread_id;
      b.append(meta); b.disabled = !t.ok;
      if (t.thread_id === binding?.thread_id) b.setAttribute('aria-current', 'true');
      b.onclick = () => open(t.thread_id);
      return b;
    });
    container.replaceChildren(...(buttons.length ? buttons : ['No saved conversations.']));
    if (focusedId) buttons.find(b => b.dataset.thread === focusedId)?.focus({preventScroll: true});
  }
  let listRevision = 0;
  async function refreshThreads() {
    const serial = ++listRevision;
    try {
      const result = await request('/api/threads', {signal});
      if (!signal.aborted && serial === listRevision) { threads = result.threads; list(); }
    } catch (error) { if (!signal.aborted && serial === listRevision) announce(`Library: ${error.message}`); }
  }
  async function open(id) {
    closeDrawer();
    threadRead?.abort();
    const view = ++revision, controller = threadRead = new AbortController();
    loading = true; controls(); announce('Opening conversation');
    try {
      const result = await request(`/api/threads/${encodeURIComponent(id)}`, {signal: controller.signal});
      if (!same(view)) return;
      binding = result.meta; history = [];
      $('draft').value = '';
      const fragment = document.createDocumentFragment();
      for (const m of result.messages) fragment.append(line(m.role === 'user' ? 'user' : 'bot', m.content,
        m.role === 'user' ? 'You' : binding.character_snapshot?.name || 'Assistant'));
      messages.replaceChildren(fragment); end();
      identities(); list(); showArtwork(); log.focus({preventScroll: true});
      announce(`Opened conversation with ${result.messages.length} messages`);
    } catch (error) {
      if (same(view)) { add('err', error.message); announce(error.message); }
    } finally { if (same(view)) { loading = false; controls(); } }
  }
  function fresh(focus = true) {
    threadRead?.abort(); ++revision; loading = false;
    binding = null; history = []; $('draft').value = ''; messages.replaceChildren();
    add('sys', 'New session. Choose a character and persona in the library, or send a raw message.');
    identities(); list(); showArtwork();
    if (focus) { closeDrawer(false); $('draft').focus(); }
  }
  async function send() {
    const draft = $('draft'), text = draft.value.trim();
    if (!text || $('send').disabled) return;
    const view = revision, id = cardId(), pid = personaId(), old = binding;
    const speaker = old?.character_snapshot?.name || cards.find(c => c.id === id)?.name || 'Assistant';
    const turn = {role: 'user', content: text};
    draft.value = ''; sending = true; controls(); onGeneration(true); end();
    add('user', text); announce('Waiting for response');
    try {
      const result = await request('/api/chat', {method: 'POST', body: id ? {
        character_id: id, persona_id: pid || null, thread_id: old?.thread_id || null,
        messages: [turn], max_tokens: 1024
      } : {messages: [...history, turn], max_tokens: 512}});
      if (signal.aborted) return;
      const response = id ? result.response : result;
      const content = response?.choices?.[0]?.message?.content;
      const model = typeof response?.model === 'string' ? response.model : '';
      if (typeof content === 'string' && content.trim()) onReply(model);
      if (id) refreshThreads();
      if (!same(view)) return;
      if (id) {
        binding = {...old, thread_id: result.thread_id, character_id: id, persona_id: pid || 'default', model: model || old?.model};
        identities(); list();
      }
      if (typeof content === 'string' && content.trim()) {
        add('bot', content, speaker);
        if (!id) history.push(turn, {role: 'assistant', content});
        announce('Response received');
      } else { add('err', 'Provider returned no usable response.'); announce('No usable response'); }
    } catch (error) {
      if (signal.aborted) return;
      if (id) refreshThreads();
      if (same(view)) {
        add('err', id ? `${error.message}. The user turn may already be saved; reopen the conversation before retrying.` : error.message);
        announce(error.message);
      }
    } finally {
      if (!signal.aborted) { sending = false; controls(); onGeneration(false); }
    }
  }
  on($('new-chat'), 'click', () => fresh());
  on($('character'), 'change', () => { selection.character = $('character').value; controls(); showArtwork(); });
  on($('persona'), 'change', () => { selection.persona = $('persona').value; controls(); });
  on($('composer'), 'submit', event => { event.preventDefault(); send(); });
  on($('draft'), 'keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault(); send();
    }
  });
  on(log, 'scroll', () => { $('jump').hidden = atBottom(); });
  on($('jump'), 'click', () => { end(); log.focus({preventScroll: true}); });
  on($('art'), 'error', () => { if (artUrl) clearArt('Artwork unavailable'); });
  signal.addEventListener('abort', () => {
    threadRead?.abort(); artworkRead?.abort(); clearArt('No artwork configured');
    messages.replaceChildren(); $('threads').replaceChildren(); $('draft').value = '';
    for (const id of ['binding', 'readout', 'tagline', 'display-name', 'thread-label', 'announcement']) $(id).textContent = '';
    $('character').replaceChildren(); $('persona').replaceChildren();
  }, {once: true});
  async function load() {
    fresh(false);
    const settled = await Promise.allSettled([request('/api/characters', {signal}), request('/api/personas', {signal})]);
    if (signal.aborted) return;
    const [characterList, personaList] = settled;
    if (characterList.status === 'fulfilled') {
      cards = characterList.value.cards;
      for (const error of characterList.value.errors || []) add('err', error);
    } else add('err', `Character library: ${characterList.reason.message}`);
    if (personaList.status === 'fulfilled') personas = personaList.value.personas;
    else add('err', `Persona library: ${personaList.reason.message}`);
    ready = true; identities(); showArtwork(); await refreshThreads();
  }
  return {load};
}
