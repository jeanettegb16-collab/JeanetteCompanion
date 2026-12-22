import {inspector} from './inspector.js';
import {$} from './api.js';

import {message, artworkCache, applyFraming} from './message.js';

export function createChat(request, signal, {closeDrawer, onGeneration, onReply, loadArt}) {
  loadArt ??= artworkCache(request, signal);
  function line(role, text, label, timestamp, bindingView = binding) {
    const who = role === 'user' ? 'persona' : 'character';
    const normal = role === 'user' || role === 'bot';
    const speaker = normal && bindingView ? bindingView[`${who}_snapshot`]?.display_name || bindingView[`${who}_snapshot`]?.name || bindingView[`${who}_id`] : label;
    const digest = normal && bindingView?.artwork?.version === 1 && bindingView.artwork[`${who}_avatar`];
    return message(role, text, String(speaker || label), digest, loadArt, timestamp, bindingView?.[`${who}_snapshot`]?.artwork?.avatar);
  }
  let cards = [], personas = [], threads = [], binding, history = [], hasSavedTurns = false, revision = 0;
  let ready = false, sending = false, loading = false, threadRead, artworkRead, artUrl;
  const on = (node, event, callback) => node.addEventListener(event, callback, {signal});
  const log = $('log'), messages = $('messages');
  function replaceMessages(...nodes) {
    for (const article of messages.children) article.releaseArtwork?.();
    messages.replaceChildren(...nodes);
  }
  const announce = text => { $('announcement').textContent = text; };
  const atBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 48;
  function end() { log.scrollTop = log.scrollHeight; $('jump').hidden = true; }
  function add(role, text, speaker = {user: 'You', bot: 'Assistant', sys: 'Console', err: 'Notice'}[role], timestamp) {
    const anchor = atBottom();
    const node = line(role, text, speaker, timestamp); messages.append(node);
    if (anchor) end(); else $('jump').hidden = false;
    return node;
  }
  function same(view) { return !signal.aborted && view === revision; }
  const cardId = () => binding ? binding.character_id : $('character').value;
  const personaId = () => binding ? binding.persona_id : $('persona').value;
  const validBinding = () => !binding || Boolean(binding.active_binding);
  const requestBody = turn => ({character_id:cardId(), persona_id:personaId() || null, thread_id:binding?.thread_id || null, messages:[turn]});
  const panel = inspector(request,signal,()=>({binding,cards,personas,hasSavedTurns,body:()=>requestBody({role:'user',content:$('draft').value.trim()})}),open);
  on($('draft'),'input',()=>panel.invalidate());
  const presentation = snap => snap && ({character_id:snap.character.id, persona_id:snap.persona.id,character_snapshot:snap.character.presentation,persona_snapshot:snap.persona.presentation,artwork:{version:1,...snap.character.art,...snap.persona.art}});
  function controls() {
    $('inspect-chat').disabled = !cardId() || loading || sending;
    $('draft').readOnly = loading;
    $('send').disabled = !ready || loading || sending || !validBinding();
    $('character').disabled = $('persona').disabled = Boolean(binding) || loading || sending || !ready;
    $('thread-label').textContent = binding?.thread_id ?? (loading ? 'OPENING…' : 'NEW SESSION');
    $('binding').textContent = !binding ? 'Select identities before sending.' : validBinding() ?
      `Saved identity: ${binding.character_id} / ${binding.persona_id}. Bound revision ${binding.active_binding.slice(0,12)}.` :
      `Saved identity: ${binding.character_id} / ${binding.persona_id}. Legacy prompt unknown. Initialize from Inspect / configure.`;
    $('readout').textContent = binding ? `Character: ${cardId()} · Persona: ${personaId()} · Saved model: ${binding.model || 'not recorded'}` :
      cardId() ? `Character: ${cardId()} · Persona: ${personaId() || 'default'}` : 'Raw chat · transcript kept until this session changes';
  }
  function options(node, items, blank, current, missingLabel) {
    const opts = blank ? [new Option(blank, '')] : [];
    for (const item of items) opts.push(new Option(item.display_name || item.name, item.id));
    if (current && !items.some(item => item.id === current)) opts.push(new Option(missingLabel || current, current));
    node.replaceChildren(...opts);
    if (opts.some(option => option.value === current)) node.value = current;
  }
  let selection = {character: '', persona: ''}, defaultPersona = 'default';
  function identities() {
    options($('character'), cards, 'Raw / no character', binding?.character_id || (cards.some(c => c.id === selection.character) ? selection.character : ''),
      binding?.character_snapshot?.name);
    options($('persona'), personas, null, binding?.persona_id || (personas.some(p => p.id === selection.persona) ? selection.persona : defaultPersona),
      binding?.persona_snapshot?.name);
    controls();
  }
  let dossierLease, backgroundLease;
  function showBackground(digest, framing) {
    const img = $('chat-background'); img.hidden = true; img.removeAttribute('src');
    backgroundLease?.release(); backgroundLease = null;
    if (!digest || signal.aborted) return;
    const lease = backgroundLease = loadArt(digest);
    lease.url.then(url => { if (backgroundLease === lease && !signal.aborted) { applyFraming(img, framing); img.src = url; img.hidden = false; } }).catch(() => {});
  }
  function clearArt(text) {
    $('art').hidden = true; $('art').removeAttribute('src');
    if (dossierLease) dossierLease.release();
    else if (artUrl) URL.revokeObjectURL(artUrl);
    dossierLease = null;
    artUrl = null; $('art-empty').hidden = false; $('art-empty').textContent = text;
  }
  async function showArtwork() {
    artworkRead?.abort();
    const id = cardId(), card = cards.find(c => c.id === id);
    const name = binding ? binding.character_snapshot?.display_name || binding.character_snapshot?.name || id : card?.display_name || card?.name || id || 'No character selected';
    $('display-name').textContent = name;
    $('tagline').textContent = (binding ? binding.character_snapshot?.tagline : card?.tagline) || '';
    const framing = (binding ? binding.character_snapshot?.artwork : card?.artwork)?.display;
    const bgFrame = (binding ? binding.character_snapshot?.artwork : card?.artwork)?.background;
    const digest = binding ? (binding.artwork?.version === 1 && binding.artwork.display) : framing?.digest;
    showBackground(binding ? binding.artwork?.background : bgFrame?.digest, bgFrame);
    const available = digest || (!binding && card?.legacy_display);
    clearArt(available ? 'Loading artwork…' : 'No artwork configured');
    if (!available) return;
    const controller = artworkRead = new AbortController();
    try {
      const lease = digest ? (dossierLease = loadArt(digest)) : null;
      const blob = lease ? await lease.url : await request(`/api/characters/${encodeURIComponent(id)}/media?kind=${card.legacy_display}`,
        {signal: controller.signal, raster: true});
      if (signal.aborted || controller.signal.aborted) return;
      artUrl = lease ? blob : URL.createObjectURL(blob);
      $('art-frame').style.aspectRatio = applyFraming($('art'), framing);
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
  const discardDraft = () => !$('draft').value.trim() || window.confirm('Discard unsent message?');
  async function open(id) {
    const switching = id !== binding?.thread_id;
    if (switching && !discardDraft()) return;
    closeDrawer();
    threadRead?.abort();
    const view = ++revision, controller = threadRead = new AbortController();
    loading = true; controls(); announce('Opening conversation');
    try {
      const result = await request(`/api/threads/${encodeURIComponent(id)}`, {signal: controller.signal});
      if (!same(view)) return;
      panel.reset(); hasSavedTurns = result.messages.length > 0; binding = {...result.meta, ...presentation(result.meta.binding_revisions?.[result.meta.active_binding])}; history = [];
      if (switching) $('draft').value = '';
      const fragment = document.createDocumentFragment();
      for (const m of result.messages) fragment.append(line(m.role === 'user' ? 'user' : 'bot', m.content,
        m.role === 'user' ? 'You' : 'Assistant', m.ts, presentation(result.meta.binding_revisions?.[m.binding_ref]) || result.meta));
      replaceMessages(fragment); end();
      identities(); list(); showArtwork(); log.focus({preventScroll: true});
      announce(`Opened conversation with ${result.messages.length} messages`);
    } catch (error) {
      if (same(view)) { add('err', error.message); announce(error.message); }
    } finally { if (same(view)) { loading = false; controls(); } }
  }
  function fresh(focus = true) {
    threadRead?.abort(); ++revision; loading = false;
    panel.reset(); hasSavedTurns = false; binding = null; history = []; $('draft').value = ''; replaceMessages();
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
    const provisional = add('user', text, old?.persona_snapshot?.name || (id && personas.find(p => p.id === pid)?.name) || 'You'); announce('Waiting for response');
    try {
      const result = await request('/api/chat', {method: 'POST', body: id ? {...requestBody(turn), ...panel.outgoing()} : {messages: [...history, turn], max_tokens: 512}});
      if (signal.aborted) return;
      const response = id ? result.response : result;
      const content = response?.choices?.[0]?.message?.content;
      const model = typeof response?.model === 'string' ? response.model : '';
      if (typeof content === 'string' && content.trim()) onReply(model);
      if (id) refreshThreads();
      if (!same(view)) return;
      if (id) {
        panel.reset(); hasSavedTurns = true; binding = result.binding;
        provisional.releaseArtwork?.();
        provisional.replaceWith(line('user', text, 'You', result.saved_at[0]));
        identities(); list();
        if (!old) showArtwork();
      }
      if (typeof content === 'string' && content.trim()) {
        add('bot', content, speaker, id ? result.saved_at[1] : undefined);
        if (!id) history.push(turn, {role: 'assistant', content});
        announce('Response received');
      } else {
        add('err', id ? 'Your message is saved, but the provider returned no usable reply. Continue without resending it.' : 'Provider returned no usable response.');
        announce('No usable response');
      }
    } catch (error) {
      if (signal.aborted) return;
      if (id) refreshThreads();
      if (same(view)) {
        if (id && error.savedThread) {
          const notice = add('err', `${error.message}. Your message is saved. Open the conversation to continue without resending it.`);
          const recover = document.createElement('button');
          recover.type = 'button';
          recover.textContent = 'Open saved conversation';
          on(recover, 'click', () => open(error.savedThread));
          notice.append(recover);
          announce('Reply failed. Your message is saved.');
        } else {
          add('err', id ? `${error.message}. Delivery is unconfirmed. Check the conversation before resending.` : error.message);
          announce(error.message);
        }
      }
    } finally {
      if (!signal.aborted) { sending = false; controls(); onGeneration(false); }
    }
  }
  on($('new-chat'), 'click', () => { if (discardDraft()) fresh(); });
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
    threadRead?.abort(); artworkRead?.abort(); clearArt('No artwork configured'); showBackground(null);
    replaceMessages(); $('threads').replaceChildren(); $('draft').value = '';
    for (const id of ['binding', 'readout', 'tagline', 'display-name', 'thread-label', 'announcement']) $(id).textContent = '';
    $('character').replaceChildren(); $('persona').replaceChildren();
  }, {once: true});
  async function refreshIdentities() {
    const settled = await Promise.allSettled([request('/api/characters', {signal}), request('/api/personas', {signal})]);
    if (signal.aborted) return;
    const [characterList, personaList] = settled;
    if (characterList.status === 'fulfilled') {
      cards = characterList.value.cards;
      for (const error of characterList.value.errors || []) add('err', error);
    } else add('err', `Character library: ${characterList.reason.message}`);
    if (personaList.status === 'fulfilled') { personas = personaList.value.personas; defaultPersona = personaList.value.default_id; }
    else add('err', `Persona library: ${personaList.reason.message}`);
    ready = true; identities(); showArtwork(); await refreshThreads();
  }
  async function load() { fresh(false); await refreshIdentities(); }
  async function choose(kind, id) {
    if (binding) {
      if (!discardDraft()) return;
      fresh(false);
    }
    selection[kind] = id;
    await refreshIdentities();
  }
  return {load, refreshIdentities, choose};
}
