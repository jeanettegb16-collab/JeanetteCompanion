import {$} from './api.js';

const node = (tag, text) => Object.assign(document.createElement(tag), {textContent: text || ''});
export function inspector(request, signal, state, reopen) {
  const dialog = $('inspector'), host = $('inspector-body');
  let inspected, generation = {}, serial = 0;
  function close() { serial++; dialog.close(); }
  function reset() { close(); inspected = undefined; generation = {}; host.replaceChildren(); }
  signal.addEventListener('abort', reset, {once: true});
  $('close-inspector').addEventListener('click', close, {signal});
  $('inspect-chat').addEventListener('click', open, {signal});
  function outgoing() { return {generation, inspected}; }
  function open() {
    const seq = ++serial, {binding, cards, personas, hasSavedTurns, body} = state();
    const alive = () => !signal.aborted && seq === serial && dialog.open;
    host.replaceChildren(); dialog.showModal();
    const note = node('p', binding ? `Bound: ${binding.character_id} / ${binding.persona_id} Â· ${binding.active_binding || 'Legacy: historical prompt unknown'} · ${binding.binding_status || (binding.active_binding?'captured':'legacy')}` : 'New conversation â€” inspect the selected identities and draft.');
    const status = node('p'), report = node('div'); status.setAttribute('role','status'); host.append(note, status);
    function button(parent, text, fn) { const b = node('button', text); b.type = 'button'; parent.append(b); b.onclick = async () => { b.disabled = true; try { await fn(); } catch(e) { if (alive()) status.textContent = e.message; } finally { b.disabled = false; } }; return b; }
    function section(parent, title, value) { const d = node('details'), pre = node('pre', typeof value === 'string' ? value : JSON.stringify(value,null,2)); d.append(node('summary',title),pre); button(d,'Copy',()=>navigator.clipboard.writeText(pre.textContent)); parent.append(d); }
    host.append(node('small','Only set optional samplers supported by your provider. Blank inherits. Inspect draft applies values to the next send; save overrides to keep them on this conversation. Alternate greeting is a zero-based opening index.'));
    const controls = node('details'); controls.append(node('summary','Generation & prompt overrides')); host.append(controls);
    const inputs = {}, bound = binding?.binding_revisions?.[binding.active_binding]?.overrides || binding?.overrides || {};
    for (const key of ['temperature','top_p','max_tokens','frequency_penalty','presence_penalty','seed','stop','context_limit','alternate_greeting','system_prompt']) {
      if (key === 'alternate_greeting' && hasSavedTurns) continue;
      const label = node('label',key.replaceAll('_',' ')), field = node(key === 'system_prompt' ? 'textarea' : 'input');
      const value = generation[key] ?? bound[key]; field.value = Array.isArray(value) ? JSON.stringify(value) : value ?? ''; field.placeholder = key === 'stop' ? 'JSON list; blank inherits' : 'Inherit'; label.append(field); controls.append(label); inputs[key] = field;
    }
    const empty = node('input'); empty.type='checkbox'; empty.checked=(generation.system_prompt ?? bound.system_prompt) === ''; const el=node('label','Explicitly empty base prompt'); el.append(empty); controls.append(el);
    function values() { const v={}; for(const [k,input] of Object.entries(inputs)){ if(input.value !== '') v[k] = k==='system_prompt' ? input.value : k==='stop' ? JSON.parse(input.value) : Number(input.value); } if(empty.checked) v.system_prompt=''; return v; }
    button(host,'Inspect draft',async()=>{ const v=values(); const r=await request('/api/chat/inspect',{method:'POST',signal,body:{...body(),generation:v}}); if(!alive())return; generation=v; inspected=r.payload_revision; report.replaceChildren(); status.textContent=`Estimated input ${r.estimated_input} Â· reserved output ${r.reserved_output} Â· context ${r.context_limit}. ${r.estimate_method}`;
      for(const [k,title] of [['payload','Outgoing provider JSON'],['layers','Resolved prompt layers'],['included','Included history'],['excluded','Excluded history'],['draft','Draft'],['identities','Bound identities'],['binding','Binding revision'],['source_revisions','Component revisions'],['global_source','Global prompt source']]) section(report,title,r[k]); });
    if(binding){ const actions=node('details'); actions.append(node('summary','Refresh or rebind conversation')); host.append(actions);
      async function review(change){ const path=`/api/threads/${encodeURIComponent(binding.thread_id)}/binding`; const send=body=>request(path,{method:'POST',signal,body}); const r=await send(change); if(!alive())return; report.replaceChildren(); section(report,'Current',r.before); section(report,'Proposed',r.after); report.lastChild.open=true; status.textContent=r.changed?'Review changes. Only future messages use the new revision.':'Already current.'; if(r.changed)button(report,'Confirm for subsequent messages',async()=>{await send({...change,expected:r.expected,confirm:r.candidate}); if(alive()){close(); await reopen(binding.thread_id);}}); }
      if(!binding.active_binding){
        const options={}; for(const [role,list] of [['character',cards],['persona',personas]]){const select=node('select'); select.add(new Option(`Original: ${binding[role+'_id']}`,binding[role+'_id'])); list.forEach(r=>select.add(new Option(r.name,r.id))); const label=node('label',role); label.append(select); actions.append(label); options[role]=select;}
        button(actions,'Preview initialization from current library',()=>review({part:'initialize',character_id:options.character.value,persona_id:options.persona.value}));
      }
      else {for(const [part,list] of [['character',cards],['persona',personas]]) { const label=node('label',part), select=node('select'); select.add(new Option('Current binding','')); list.forEach(x=>select.add(new Option(x.name,x.id))); label.append(select); actions.append(label); button(actions,`Compare / refresh ${part}`,()=>review({part,id:select.value})); } button(actions,'Compare global prompt',()=>review({part:'global'})); button(controls,'Preview saving conversation overrides',()=>review({part:'overrides',values:values()})); }
    }
    host.append(report);
  }
  return {outgoing, reset, invalidate(){ inspected=undefined; }};
}
