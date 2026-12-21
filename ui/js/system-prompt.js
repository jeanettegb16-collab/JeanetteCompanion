import {button, confirmDiscard, el, label} from './studio.js';

export function createSystemPrompt(host, request, signal) {
  const path = '/api/settings/system-prompt';
  const form = el('form', '', {className: 'section fields prompt-editor'});
  const text = el('textarea', '', {rows: 19, spellcheck: false});
  const count = el('output'), status = el('p', '', {role: 'status'});
  const backups = el('select'), actions = el('div', '', {className: 'studio-actions'});
  let record, busy = false;
  function dirty() { return Boolean(record && record.content !== text.value); }
  function update() {
    count.value = `${Array.from(text.value).length.toLocaleString()} characters · token count depends on the provider tokenizer`;
  }
  function discard() { if (record) text.value = record.content; update(); status.textContent = ''; }
  async function execute(fn) {
    if (busy || signal.aborted) return;
    busy = true; form.inert = true;
    try { await fn(); }
    catch (error) { if (!signal.aborted) status.textContent = error.message; }
    finally { busy = false; form.inert = false; }
  }
  async function read() {
    record = await request(path, {signal}); discard();
    if (!record.is_set) status.textContent = 'No local prompt is set; character mode is using the shipped default.';
    const list = await request('/api/settings/backups', {signal});
    backups.replaceChildren(new Option('Select a backup', ''), ...list.backups.filter(b => /^system~|^system_prompt_/.test(b.name)).reverse()
      .map(b => new Option(`${b.modified} - ${b.name}${b.source ? ' (legacy location)' : ''}`, JSON.stringify({backup: b.name, source: b.source}))));
  }
  const save = el('button', 'Save system prompt', {type: 'submit', className: 'primary'});
  actions.append(save, button('Cancel', () => { if (!dirty() || confirmDiscard()) discard(); }),
    button('Load shipped default', () => { if (!record) return; text.value = record.default_content; update(); status.textContent = 'Default loaded into editor. Save to apply it.'; }));
  const restore = button('Restore selected backup', () => {
    if (!backups.value || (dirty() && !confirmDiscard()) || !confirm('Replace the saved system prompt with this backup?')) return;
    execute(async () => {
      await request('/api/settings/restore', {method: 'POST', signal, body: JSON.parse(backups.value)});
      await read(); status.textContent = 'Backup restored';
    });
  });
  text.oninput = () => { update(); status.textContent = dirty() ? 'Unsaved changes' : ''; };
  form.onsubmit = event => {
    event.preventDefault();
    execute(async () => {
      const result = await request(path, {method: 'PUT', signal, body: {content: text.value}});
      await read(); status.textContent = result.backup ? `Saved. Backup: ${result.backup}` : 'Saved';
    });
  };
  form.append(el('p', 'This is the leading global layer for character conversations. Saving an empty editor intentionally omits that layer. Raw chat sends only the messages you provide. Character instructions and persona details remain separate.'),
    label('Global system prompt', text), count, actions, label('System prompt backups', backups), restore, status);
  host.replaceChildren(el('h1', 'Configuration / Global system prompt', {className: 'panel-title'}), form);
  update(); signal.addEventListener('abort', () => host.replaceChildren(), {once: true});
  return {load: () => execute(read), discard, canLeave: () => !busy && (!dirty() || confirmDiscard()), get dirty() { return dirty(); }};
}
