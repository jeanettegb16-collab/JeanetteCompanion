import {$, createApi} from './api.js';
import {createLayout} from './layout.js';
import {createChat} from './chat.js';
import {createInference} from './inference.js';
import {createLocalInference} from './local-inference.js';
import {artworkCache} from './message.js';
import {createStudio, confirmDiscard} from './studio.js';
import {createSystemPrompt} from './system-prompt.js';

const workspaceIds = ['chat', 'inference', 'local-inference', 'appearance-workspace', 'character-studio', 'persona-studio', 'system-prompt'];

const storageKey = 'jc_session_token';
const header = document.querySelector('.topbar');
let active, attempt;
try { localStorage.removeItem('jc_token'); } catch { /* Storage access is optional. */ }
function storedToken() { try { return sessionStorage.getItem(storageKey) || ''; } catch { return ''; } }
function storeToken(value) {
  try {
    if (value) sessionStorage.setItem(storageKey, value);
    else sessionStorage.removeItem(storageKey);
  } catch { /* Use the in-memory session when storage is unavailable. */ }
}
function value(id, text) { $(id).textContent = text; }
function lock(message = '') {
  attempt?.abort(); active?.abort(); attempt = active = null;
  storeToken('');
  header.inert = true; header.hidden = true;
  for (const id of workspaceIds) $(id).hidden = true;
  $('workspaces').replaceChildren();
  $('locked').hidden = false; $('unlock-button').disabled = false; $('token').value = '';
  value('auth-status', message); value('provider-indicator', 'Provider: not verified');
  value('model-indicator', 'Model: —'); value('generation-indicator', 'Idle');
  $('token').focus();
}
async function unlock(token) {
  attempt?.abort();
  const controller = attempt = new AbortController(), {signal} = controller;
  $('locked').hidden = false; $('unlock-button').disabled = true;
  value('auth-status', 'Checking token…');
  const request = createApi(token, () => {
    if (!signal.aborted) lock('Token rejected or missing.');
  });
  try { await request('/api/personas', {signal}); }
  catch (error) {
    if (!signal.aborted) lock(`Could not unlock: ${error.message}`);
    return;
  }
  if (signal.aborted) return;
  active = controller; attempt = null;
  storeToken(token); $('token').value = '';
  $('locked').hidden = true; header.hidden = false; header.inert = false;
  const layout = createLayout(request, signal);
  let configuredModel = '', returnedModel = '';
  function updateModel() {
    value('model-indicator', returnedModel ? `Model: ${returnedModel} (last reply)` :
      configuredModel ? `Model: ${configuredModel} (configured)` : 'Model: provider default');
  }
  const onTest = text => value('provider-indicator', `Provider: ${text}`);
  const loadArt = artworkCache(request, signal);
  const chat = createChat(request, signal, {
    loadArt,
    closeDrawer: layout.closeDrawer,
    onGeneration: busy => value('generation-indicator', busy ? 'Waiting for response' : 'Idle'),
    onReply: model => { returnedModel = model; updateModel(); onTest('chat verified'); }
  });
  const inference = createInference(request, signal, {
    onSettings: model => { if (model !== configuredModel) returnedModel = ''; configuredModel = model; updateModel(); },
    onTest
  });
  const localInference = createLocalInference(request, signal);
  let selected;
  const studioOptions = {onChanged: chat.refreshIdentities, onUse(kind, id) {
    if (select('chat', true)) chat.choose(kind, id);
  }};
  const characterStudio = createStudio($('character-studio'), 'characters', request, signal, loadArt, studioOptions);
  const personaStudio = createStudio($('persona-studio'), 'personas', request, signal, loadArt, studioOptions);
  const systemPrompt = createSystemPrompt($('system-prompt'), request, signal);
  const editors = [characterStudio, personaStudio, systemPrompt];
  const on = (node, event, callback) => node.addEventListener(event, callback, {signal});
  on(window, 'beforeunload', event => {
    if (editors.some(editor => editor.dirty)) { event.preventDefault(); event.returnValue = ''; }
  });
  const checkLock = event => {
    if (editors.some(editor => editor.dirty) && !confirmDiscard()) event.stopImmediatePropagation();
  };
  $('lock').addEventListener('click', checkLock, {capture: true, signal});
  for (const [kind, studio] of [['character', characterStudio], ['persona', personaStudio]]) {
    for (const action of ['create', 'edit']) on($(`${action}-${kind}`), 'click', () => {
      const id = action === 'edit' ? $(kind).value : '';
      if (action === 'edit' && (!id || id === '(none)')) return;
      if (select(`${kind}-studio`, true, false)) studio.open(id);
    });
  }
  on($('edit-system-prompt'), 'click', () => select('system-prompt', true));
  const workspaces = [
    {id: 'chat', name: 'Chat', focus: 'draft'},
    {id: 'character-studio', name: 'Character Studio', session: characterStudio, load: characterStudio.load},
    {id: 'persona-studio', name: 'Persona Studio', session: personaStudio, load: personaStudio.load},
    {id: 'system-prompt', name: 'System prompt', session: systemPrompt, load: systemPrompt.load},
    {id: 'inference', name: 'Inference', load: inference.load},
    {id: 'local-inference', name: 'Local Inference', load: localInference.load, leave: localInference.pause},
    {id: 'appearance-workspace', name: 'Appearance'}
  ];
  function select(id, focus = false, load = true) {
    if (selected?.id === id) return true;
    if (selected?.session && !selected.session.canLeave()) return false;
    selected?.session?.discard();
    selected?.leave?.();
    selected = workspaces.find(entry => entry.id === id);
    layout.closeDrawer(false);
    for (const entry of workspaces) {
      $(entry.id).hidden = entry.id !== id;
      entry.button.setAttribute('aria-current', String(entry.id === id));
      if (entry.id === id) {
        if (load) entry.load?.();
        if (focus && entry.id === 'chat') $(entry.focus).focus();
      }
    }
    $('layout-actions').hidden = id !== 'chat';
    return true;
  }
  for (const entry of workspaces) {
    const button = entry.button = document.createElement('button');
    button.textContent = entry.name; button.setAttribute('aria-controls', entry.id);
    button.onclick = () => select(entry.id, true); $('workspaces').append(button);
  }
  select('chat'); $('draft').focus(); layout.load(); chat.load(); inference.load();
}
$('unlock-form').onsubmit = event => {
  event.preventDefault();
  const token = $('token').value.trim();
  if (token && !$('unlock-button').disabled) unlock(token);
};
$('lock').onclick = () => lock();
async function health() {
  try {
    const response = await fetch('/health', {cache: 'no-store', signal: AbortSignal.timeout(5000)});
    if (!response.ok) throw new Error();
    const info = await response.json();
    if (info.status !== 'ok') throw new Error();
    value('health', 'Backend: online'); value('version', `COMPANION ${info.version || ''}`);
  } catch { value('health', 'Backend: unreachable'); }
}
health(); setInterval(health, 30000);
{
  const token = storedToken();
  if (token) { header.hidden = true; unlock(token); }
  else lock();
}
