import {applyFraming} from './message.js';

const labels = {
  name: 'Name', display_name: 'Display name', tagline: 'Tagline', description: 'Description',
  personality: 'Personality', scenario: 'Scenario', instruction: 'Character instructions',
  system_prompt: 'Character-specific system prompt', initial_messages: 'Initial messages',
  alternate_greetings: 'Alternate greetings', example_dialogue: 'Example dialogue', reminder: 'Reminder',
  post_history_instructions: 'Post-history instructions', notes: 'Notes', tags: 'Tags (one per line)',
  appearance: 'Appearance', background_text: 'Background information', instructions: 'Persona instructions'
};
const fieldGroups = {
  characters: [['Identity and description', 'name', 'display_name', 'tagline', 'description', 'personality', 'scenario'],
    ['Prompt and greetings', 'instruction', 'system_prompt', 'initial_messages', 'alternate_greetings', 'example_dialogue', 'reminder', 'post_history_instructions']],
  personas: [['Identity and description', 'name', 'display_name', 'description', 'appearance', 'background_text', 'instructions']]
};
const active = {characters: new Set(['instruction', 'initial_messages', 'reminder']), personas: new Set(['name', 'description'])};
const slots = {characters: {card: 'Character card artwork', avatar: 'Message profile picture', display: 'Dedicated character display', background: 'Conversation background'},
  personas: {avatar: 'Message profile picture', display: 'Optional persona display artwork'}};
const single = new Set(['name', 'display_name', 'tagline']);
const visual = new Set(['display_name', 'name', 'tagline', 'notes', 'tags']);
export const el = (tag, text = '', props = {}) => Object.assign(document.createElement(tag), {textContent: text}, props);
export function button(text, action) { const b = el('button', text, {type: 'button'}); b.onclick = action; return b; }
export function label(text, input) { const l = el('label', text); l.append(input); return l; }
export const confirmDiscard = () => confirm('Discard unsaved changes?');

export function createStudio(host, kind, request, signal, loadArt, {onChanged, onUse}) {
  const character = kind === 'characters', singular = character ? 'character' : 'persona';
  const path = `/api/studio/${kind}`, recordPath = id => `${path}/${encodeURIComponent(id)}`;
  const status = el('p', '', {role: 'status', className: 'hint'}), grid = el('div', '', {className: 'studio-grid section'});
  const side = el('aside', '', {className: 'fields studio-sidebar'}), editor = el('div', '', {className: 'studio-editor'});
  const search = el('input', '', {type: 'search', placeholder: 'Name, ID or tags'});
  const list = el('div', '', {className: 'thread-list'}), trash = el('div', '', {className: 'thread-list'}), deleted = el('details');
  deleted.append(el('summary', 'Deleted records'), trash);
  let data = {records: [], deleted: []}, current, dirty = false, busy = false;
  const leases = new Set();
  function release() { for (const lease of leases) lease.release(); leases.clear(); }
  function canLeave() { return !busy && (!dirty || confirmDiscard()); }
  function changed() { dirty = true; status.textContent = 'Unsaved changes'; }
  async function execute(job) {
    if (busy || signal.aborted) return;
    busy = true; grid.inert = true;
    try { await job(); }
    catch (error) { if (!signal.aborted) status.textContent = error.message; }
    finally { busy = false; grid.inert = false; }
  }
  function renderList() {
    const q = search.value.trim().toLocaleLowerCase();
    list.replaceChildren(...data.records.filter(row => [row.id, row.name, String(row.tags)].join(' ').toLocaleLowerCase().includes(q)).map(row => {
      const b = button(row.name + (row.id === data.default_id ? ' [default]' : ''), () => open(row.id));
      b.append(el('small', row.id)); if (row.id === current?.id) b.setAttribute('aria-current', 'true');
      return b;
    }));
    trash.replaceChildren(...(data.deleted.length ? data.deleted.map(name => button(`Restore ${name}`, () => {
      if (!canLeave()) return;
      execute(async () => {
        const result = await request(`${path}/restore`, {method: 'POST', body: {name}, signal});
        await read(result.id); await refresh(); onChanged(); status.textContent = 'Record restored';
      });
    })) : ['No deleted records.']));
  }
  async function refresh() {
    data = await request(path, {signal}); signal.throwIfAborted(); renderList();
  }
  function show(record) {
    signal.throwIfAborted(); release(); current = record; dirty = false;
    const original = record.fields, form = el('form', '', {className: 'fields'});
    const state = structuredClone(original), assignment = state.artwork ??= {};
    const title = el('h2', record.revision ? `Edit ${singular}` : `New ${singular}`);
    const id = el('input', '', {required: true, value: record.id || '', readOnly: Boolean(record.revision), maxLength: 64,
      pattern: record.revision ? '.+' : '[a-z0-9][a-z0-9_\\-]{0,63}'});
    form.append(title, label('Record ID (stable file ID)', id));
    const preview = el('article', '', {className: 'studio-preview fields', hidden: true});
    function previewText() {
      preview.replaceChildren(el('h3', state.display_name || state.name || `Untitled ${singular}`),
        el('p', state.tagline || ''), el('p', state.description || 'No description'),
        el('p', state.initial_messages?.find(m => m.author === 'ai')?.content || ''));
    }
    function section(title, open) {
      const details = el('details', '', {open}), body = el('div', '', {className: 'section fields'});
      details.append(el('summary', title), body); form.append(details); return body;
    }
    for (const [heading, ...keys] of [...fieldGroups[kind], ['Organization', 'tags', 'notes']]) {
      const body = section(heading, heading === 'Identity and description');
      for (const key of keys) {
        if (key === 'initial_messages' || key === 'alternate_greetings') {
          const container = el('div', '', {className: 'fields'});
          const greeting = key === 'alternate_greetings';
          const rows = (state[key] || []).map(v => greeting ? {content: v} : {...v});
          function renderRows(rebuild = true) {
            if (rebuild) container.replaceChildren();
            rows.forEach((row, index) => {
              const panel = el('fieldset', '', {className: 'fields'}), content = el('textarea', '', {rows: 5, value: row.content});
              panel.append(el('legend', `${labels[key]} #${index + 1}`));
              if (!greeting) {
                const author = el('select'); for (const role of ['ai', 'user', 'system']) author.add(new Option(role, role));
                author.value = row.author; author.onchange = () => { row.author = author.value; sync(); };
                panel.append(label('Author', author));
              }
              content.oninput = () => { row.content = content.value; sync(); };
              panel.append(label('Message text', content), button('Remove entry', () => { rows.splice(index, 1); renderRows(); sync(); }));
              container.append(panel);
            });
          }
          function sync() { state[key] = rows.filter(row => row.content.trim()).map(row => greeting ? row.content : row); changed(); }
          body.append(el('small', greeting ? 'Opening alternatives: select a zero-based index in the conversation console before the first send.' : 'New character conversations use these turns.'), container,
            button(greeting ? 'Add alternate greeting' : 'Add initial message', () => { if (rows.length >= 80) return; rows.push({author: 'ai', content: ''}); renderRows(); changed(); container.lastElementChild.querySelector('textarea').focus(); }));
          renderRows(); continue;
        }
        const input = el(single.has(key) ? 'input' : 'textarea', '', {value: Array.isArray(state[key]) ? state[key].join('\n') : state[key] || ''});
        if (!single.has(key)) input.rows = key === 'tags' ? 3 : 8;
        if (key === 'name' || key === 'instruction') input.required = true;
        input.oninput = () => {
          state[key] = key === 'tags' ? input.value.split('\n').map(v => v.trim()).filter(Boolean) :
            ['tagline', 'reminder'].includes(key) && !input.value.trim() ? null : input.value;
          changed();
        };
        body.append(label(labels[key], input));
        body.append(el('small', active[kind].has(key) ? 'Used by inference now.' : visual.has(key) ? 'Record or presentation field.' : 'Available for captured character-mode preparation.'));
      }
    }
    const art = section('Artwork and framing', false);
    for (const [slot, name] of Object.entries(slots[kind])) {
      const box = el('fieldset', '', {className: 'fields studio-slot'}), file = el('input', '', {type: 'file', accept: 'image/png,image/jpeg,image/webp,image/gif'});
      const frame = el('div', '', {className: 'studio-art', hidden: true}), img = el('img', '', {alt: name}); frame.append(img);
      const caption = el('small'); let lease;
      const set = (name, options) => { const select = el('select'); options.forEach(v => select.add(new Option(v, v))); return [select, label(name, select)]; };
      const [fit, lfit] = set('Fit', ['cover', 'contain']), [aspect, laspect] = set('Aspect ratio', slot === 'avatar' ? ['1:1'] : ['3:4', '1:1', '4:3', '16:9']);
      const position = ['x', 'y', 'zoom'].map(key => el('input', '', {type: 'range', min: key === 'zoom' ? 100 : 0, max: key === 'zoom' ? 300 : 100}));
      const outputs = position.map(() => el('output'));
      const transforms = el('div', '', {className: 'fields'}); transforms.append(lfit, laspect);
      position.forEach((input, i) => { const field = label(['Horizontal position (%)', 'Vertical position (%)', 'Scale (%)'][i], input); field.append(outputs[i]); transforms.append(field); });
      function display() {
        if (lease) { leases.delete(lease); lease.release(); lease = null; }
        img.removeAttribute('src'); frame.hidden = true;
        const value = assignment[slot]; transforms.hidden = !value;
        caption.textContent = value ? `Object ${value.digest.slice(0, 12)}…` :
          !Object.hasOwn(assignment, slot) && record.legacy_slots?.includes(slot) ? 'Legacy file retained until replaced or removed.' : 'Not assigned';
        if (!value) return;
        fit.value = value.fit; aspect.value = value.aspect;
        [value.x, value.y, value.zoom].forEach((v, i) => { position[i].value = v; outputs[i].value = v; });
        frame.style.aspectRatio = applyFraming(img, value);
        const pending = lease = loadArt(value.digest); leases.add(pending);
        pending.url.then(url => { if (lease === pending && frame.isConnected && !signal.aborted) { img.src = url; frame.hidden = false; } })
          .catch(() => { if (lease === pending && frame.isConnected) caption.textContent = 'Stored artwork unavailable'; });
      }
      function adjust() {
        if (!assignment[slot]) return;
        const [x, y, zoom] = position.map(v => Number(v.value));
        Object.assign(assignment[slot], {fit: fit.value, aspect: aspect.value, x, y, zoom});
        [x, y, zoom].forEach((v, i) => { outputs[i].value = v; });
        frame.style.aspectRatio = applyFraming(img, assignment[slot]); changed();
      }
      for (const input of [fit, aspect, ...position]) input.oninput = adjust;
      async function upload(originalFile) {
        if (!originalFile) return;
        if (originalFile.size > 16 * 1024 * 1024) { status.textContent = 'Maximum file size is 16 MiB'; return; }
        await execute(async () => {
          const {digest} = await request('/api/artwork', {method: 'POST', upload: originalFile, signal});
          signal.throwIfAborted();
          assignment[slot] = {digest, fit: fit.value || 'cover', aspect: aspect.value, x: 50, y: 50, zoom: 100};
          changed(); display();
        });
      }
      file.onchange = () => { const f = file.files[0]; file.value = ''; upload(f); };
      box.ondragover = event => event.preventDefault();
      box.ondrop = event => { event.preventDefault(); upload(event.dataTransfer.files[0]); };
      box.append(el('legend', name), label(`Upload ${name.toLowerCase()}`, file), el('small', 'Choose or drop a raster file.'), caption, frame, transforms,
        button('Remove assignment', () => { assignment[slot] = null; changed(); display(); }));
      art.append(box); display();
    }
    const actions = el('div', '', {className: 'studio-actions'});
    const save = el('button', 'Save', {type: 'submit', className: 'primary'});
    form.onsubmit = event => {
      event.preventDefault();
      execute(async () => {
        let saveRevision=record.revision || null;
        if(record.imported && data.records.some(r=>r.id===id.value.trim())){
          const existing=await request(recordPath(id.value.trim()),{signal});
          if(!confirm(`Replace imported fields on ${existing.fields.name} (${existing.id})? A backup will be kept.`)) return;
          saveRevision=existing.revision;
        }
        const saved = await request(recordPath(id.value.trim()), {method: 'PUT', signal,
          body: {fields: state, revision: saveRevision, duplicate_from: record.duplicateFrom || null}});
        show(saved); await refresh(); onChanged(); status.textContent = saved.backup ? `Saved. Backup: ${saved.backup}` : 'Saved';
      });
    };
    if (character && record.revision) for(const fmt of ['json','png']) actions.append(button(`Export ${fmt.toUpperCase()}`,()=>execute(async()=>{
      const data=await request(`/api/cards/${encodeURIComponent(record.id)}/export/${fmt}`,{signal,raster:fmt==='png'});
      const url=URL.createObjectURL(fmt==='png'?data:new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
      const link=el('a','',{href:url,download:`${record.id}.${fmt}`}); link.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
    })));
    id.oninput = changed;
    actions.append(save, button('Cancel', () => { if (canLeave()) { show(record); status.textContent = 'Changes discarded'; } }),
      button('Preview record', () => { previewText(); preview.hidden = !preview.hidden; }));
    if (record.revision) {
      actions.append(button('Use in new conversation', () => { if (canLeave()) { if (dirty) show(record); onUse(singular, record.id); } }),
        button('Duplicate…', () => { if (canLeave()) show({id: '', fields: {...original, name: `${original.name || record.id} copy`}, legacy_slots: record.legacy_slots, duplicateFrom: record.id}); }),
        button('Delete…', () => {
          if (!canLeave() || !confirm(`Move ${record.id} to deleted records?`)) return;
          execute(async () => {
            await request(`${recordPath(record.id)}/delete`, {method: 'POST', body: {revision: record.revision}, signal});
            show({fields: {}}); await refresh(); onChanged(); status.textContent = 'Deleted. Restore from Deleted records.';
          });
        }));
      if (!character) actions.append(button('Set as default persona', () => execute(async () => {
        await request(`${recordPath(record.id)}/default`, {method: 'POST', signal}); await refresh(); onChanged(); status.textContent = 'Default persona saved';
      })));
    }
    form.append(actions, preview); editor.replaceChildren(form); renderList();
    // Show existing object previews after insertion into the document.
    if (!record.revision && !record.duplicateFrom) status.textContent = '';
  }
  async function read(id) { show(await request(recordPath(id), {signal})); }
  function open(id) {
    if (!canLeave()) return;
    return execute(async () => {
      if (id) await read(id); else show({fields: {}});
      await refresh();
      status.textContent = data.errors.length ? `${data.errors.length} library record(s) could not be read.` : '';
    });
  }
  side.append(button(`New ${singular}`, () => open('')), label('Search records', search), list, deleted);
  if(character){ const file=el('input','',{type:'file',accept:'.json,.png'}); side.append(label('Import V2 JSON or PNG',file));
    file.onchange=()=>{const blob=file.files[0]; file.value=''; if(!blob||!canLeave())return;
      execute(async()=>{ if(blob.size>16*1024*1024)throw Error('Card exceeds 16 MiB'); const preview=await request('/api/cards/import-preview',{method:'POST',signal,upload:blob});
        show({fields:preview.fields, imported:true}); changed(); status.textContent=preview.compatibility+' Review fields, choose an ID, then Save.'; }); };
  }
  search.oninput = renderList; grid.append(side, editor);
  host.replaceChildren(el('h1', `${character ? 'Character' : 'Persona'} Studio`, {className: 'panel-title'}), status, grid);
  signal.addEventListener('abort', () => { release(); host.replaceChildren(); }, {once: true});
  return {open, canLeave, discard() { if (dirty && current) show(current); }, get dirty() { return dirty; }, load() { if (!current) open(''); }};
}
