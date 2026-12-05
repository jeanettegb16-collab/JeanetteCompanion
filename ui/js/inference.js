import {$} from './api.js';

const path = '/api/settings/inference';

export function createInference(request, signal, {onSettings, onTest}) {
  let loaded = false;
  const fields = $('provider-fields'), status = $('provider-status'), dropdown = $('provider-models');
  const on = (node, event, callback) => node.addEventListener(event, callback, {signal});
  function show(settings) {
    $('provider-url').value = settings.base_url;
    $('provider-model').value = settings.model || '';
    $('provider-key').value = '';
    $('clear-key').checked = false;
    $('key-state').textContent = settings.key_saved ? 'Key saved for this URL only.' :
      settings.key_configured ? 'Legacy key configured for this URL only.' : 'No API key configured.';
    onSettings(settings.model || '');
  }
  async function models() {
    dropdown.replaceChildren(new Option('Enter model ID manually', ''));
    $('model-status').textContent = 'Discovering models…';
    try {
      const result = await request('/api/inference/models', {signal});
      if (signal.aborted) return;
      const ids = [...new Set(result.models.map(model => model?.id).filter(id => typeof id === 'string' && id.trim()))];
      for (const id of ids) dropdown.add(new Option(id, id));
      dropdown.value = ids.includes($('provider-model').value) ? $('provider-model').value : '';
      $('model-status').textContent = ids.length ? '' : 'No models listed. Enter an ID manually.';
    } catch { if (!signal.aborted) $('model-status').textContent = 'Discovery unavailable. Enter an ID manually.'; }
  }
  async function load() {
    if (loaded || fields.dataset.loading) return;
    fields.dataset.loading = 'true'; fields.disabled = true;
    try {
      const settings = await request(path, {signal});
      if (signal.aborted) return;
      show(settings); loaded = true; status.textContent = '';
      await models();
    } catch (error) { if (!signal.aborted) status.textContent = error.message; }
    finally { if (!signal.aborted) { fields.disabled = !loaded; delete fields.dataset.loading; } }
  }
  on($('provider-url'), 'input', () => { $('provider-key').value = ''; });
  on(dropdown, 'change', () => {
    if (dropdown.value) $('provider-model').value = dropdown.value;
    else $('provider-model').focus();
  });
  on($('provider-form'), 'submit', async event => {
    event.preventDefault();
    if (fields.disabled) return;
    const body = {base_url: $('provider-url').value, model: $('provider-model').value};
    if ($('clear-key').checked) body.api_key = '';
    else if ($('provider-key').value) body.api_key = $('provider-key').value;
    $('provider-key').value = '';
    fields.disabled = true; status.textContent = 'Saving…';
    try {
      const settings = await request(path, {method: 'PUT', body, signal});
      if (signal.aborted) return;
      show(settings); onTest('not verified'); status.textContent = 'Saved.'; await models();
    } catch (error) { if (!signal.aborted) status.textContent = error.message; }
    finally { if (!signal.aborted) fields.disabled = false; }
  });
  on($('provider-test'), 'click', async () => {
    if (fields.disabled) return;
    fields.disabled = true; status.textContent = 'Testing saved connection…';
    try {
      const result = await request(`${path}/test`, {method: 'POST', signal});
      if (signal.aborted) return;
      status.textContent = result.checked === 'chat' ? 'Chat reply received.' : 'Model list received.';
      onTest(result.checked === 'chat' ? 'chat verified' : 'model list verified');
    } catch (error) {
      if (!signal.aborted) { status.textContent = error.message; onTest('last test failed'); }
    } finally { if (!signal.aborted) fields.disabled = false; }
  });
  signal.addEventListener('abort', () => {
    $('provider-form').reset(); fields.disabled = true; delete fields.dataset.loading;
    for (const id of ['key-state', 'model-status', 'provider-status']) $(id).textContent = '';
    dropdown.replaceChildren();
  }, {once: true});
  return {load};
}
