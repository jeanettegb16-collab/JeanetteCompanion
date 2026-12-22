import {showMemory} from './inference-memory.js';

// Numeric metadata: initial, engine bounds, slider ceiling, unit.
const numeric = {
  context: [4096, 512, 1048576, 262144, 'tokens'], layers: [-1, -1, 10000, 128, 'layers'],
  expert_layers: [0, 0, 10000, 128, 'layers'], expert_host: [null, 0, null, 0, 'MiB'],
  expert_cache: [null, 0, null, 0, 'MiB / GPU'], vram_percent: [15, 5, 50, 50, '%'],
  ram_percent: [25, 5, 50, 50, '%'], batch: [0, 0, 8192, 8192, 'tokens'],
  threads: [0, 0, 512, 0, 'threads'], parallel: [1, 1, 64, 16, 'requests']
};
const fields = [
  ['context', 'Context length', 'both', 'basic', 'Higher context uses more KV memory. Presets are not model-specific limits.'],
  ['devices', 'GPUs', 'both', 'manual', 'Select one or more GPUs, or leave empty for the engine default.', 'gpus'],
  ['tensor', 'Tensor parallel', 'ninfer', 'manual', 'Distribute supported tensors across the selected GPUs.', false],
  ['split', 'GPU split weights', 'llama', 'manual', 'Comma-separated relative weights, for example 3,2.', ''],
  ['layers', 'GPU layers', 'llama', 'manual', '−1 lets llama.cpp choose; 0 uses CPU layers.'],
  ['experts', 'Expert residency', 'both', 'manual', 'Where compatible mixture-of-experts weights reside.', ['default', 'device', 'host', 'disk']],
  ['expert_layers', 'CPU expert layers', 'llama', 'manual', 'Applies with default residency.'],
  ['expert_host', 'Pinned expert budget', 'ninfer', 'manual', 'Host memory budget in host residency mode.'],
  ['expert_cache', 'Expert GPU cache', 'ninfer', 'manual', 'Per-GPU cache budget in host residency mode.'],
  ['vram_percent', 'Dedicated VRAM reserve', 'both', 'basic', 'Percentage of each selected GPU dedicated memory. NInfer uses one uniform MiB target.'],
  ['ram_percent', 'System RAM reserve', 'both', 'basic', 'Percentage of OS-visible physical RAM to leave available.'],
  ['kv_cpu', 'Keep KV cache on CPU', 'llama', 'manual', 'Trades GPU memory for CPU memory.', false],
  ['kv', 'KV cache type', 'both', 'advanced', 'Lower precision may reduce memory and affect quality.', ['default']],
  ['flash', 'Flash Attention', 'llama', 'advanced', 'Select the engine’s attention implementation.', ['auto', 'on', 'off']],
  ['batch', 'Batch / prefill chunk', 'both', 'advanced', '0 uses the engine default; NInfer takes multiples of 128.'],
  ['threads', 'CPU threads', 'both', 'advanced', '0 uses the engine default; in NInfer this controls expert workers.'],
  ['parallel', 'Parallel requests', 'both', 'advanced', 'More concurrent requests can increase memory use.'],
  ['mtp', 'Multi-token prediction', 'both', 'advanced', 'Requires a compatible model and runtime.', false],
  ['vision', 'Vision', 'both', 'advanced', 'Uses embedded vision or a compatible local GGUF projector.', false]
];
const initial = ([key, , , , , value]) => numeric[key] ? numeric[key][0] : (Array.isArray(value) ? value[0] : value === 'gpus' ? [] : value);
const pending = s => ['loading', 'planning', 'preflight'].includes(s.state);
const measured = Number.isFinite;
const reserveKeys = ['ram_percent', 'vram_percent'];
export function memoryTargets(hardware, selected, policy, engine, cpuOnly = false) {
  const ram = hardware?.ram;
  const target = (name, total, free, percent) => ({name, free,
    reserve: measured(total) && measured(percent) ? Math.ceil(total * percent / 100) : undefined});
  const ids = selected.length ? selected : (hardware?.gpus ?? []).map(g => g.index);
  const gpu = cpuOnly ? [] : ids.map(index => {
    const g = hardware?.gpus?.find(device => device.index === index);
    return target(`GPU ${index}`, g?.total_mib, g?.free_mib, (engine === 'llama' ? policy.gpu_percent?.[index] : undefined) ?? policy.vram_percent);
  });
  if (engine === 'ninfer' && gpu.length && gpu.every(g => measured(g.reserve))) {
    const targetMib = Math.max(...gpu.map(g => g.reserve));
    for (const g of gpu) g.reserve = targetMib;
  }
  return [target('System RAM', ram?.total_mib, ram?.available_mib ?? ram?.free_mib, policy.ram_percent), ...gpu];
}
export function capacityLimits(hardware, selected, policy, engine) {
  const [ram, ...gpus] = memoryTargets(hardware, selected, policy, engine);
  const budget = ({free, reserve}) => measured(free) && measured(reserve) ? Math.max(0, free - reserve) : undefined;
  return {threads: hardware?.cpu_threads, expert_host: budget(ram),
    expert_cache: gpus.length && gpus.every(g => measured(budget(g))) ? Math.min(...gpus.map(budget)) : undefined};
}
const busy = s => pending(s) || s.state === 'ready';

export function createLocalInference(request, signal) {
  const root = document.getElementById('local-inference');
  root.innerHTML = `<div class="li-shell">
    <header class="li-heading"><div><small>WORKSTATION / MODEL HOST</small><h1 id="local-inference-title">Local Inference</h1></div><output data-status></output></header>
    <div class="li-grid">
      <section class="li-panel" aria-labelledby="li-controls"><h2 id="li-controls">Load configuration</h2>
        <div class="li-selects"><label class="li-field">Engine<select data-engine><option value="ninfer">NInfer-all</option><option value="llama">llama.cpp</option></select></label>
        <label class="li-field">Local model<select data-model></select></label></div>
        <div class="li-modes"><div class="li-segment" role="group" aria-label="Control detail"><button type="button" data-basic>Basic</button><button type="button" data-advanced>Advanced</button></div>
        <div class="li-segment" role="group" aria-label="Allocation mode" title="Auto uses engine allocation defaults. Manual applies your GPU and offload choices."><button type="button" data-auto>Auto allocation</button><button type="button" data-manual>Manual</button></div></div>
        <div class="li-options" data-options></div><div class="li-options" data-gpu-overrides hidden></div><div class="li-actions" data-actions></div><p class="li-note" role="status" data-message></p>
      </section>
      <section class="li-panel" aria-labelledby="li-memory-title"><h2 id="li-memory-title">Memory dashboard</h2><div data-hardware></div><p class="li-note" aria-live="polite" data-budget></p>
        <p class="li-note" role="status" data-plan-note></p><div data-estimates></div><button type="button" data-plan>Run memory plan</button></section>
    </div>
    <section class="li-panel li-bottom"><h2>Connection &amp; diagnostics</h2><p class="li-endpoint" data-connection></p><div class="li-actions" data-connection-actions></div>
      <details><summary>Native report / engine log</summary><pre data-log></pre></details></section>
    </div>`;
  const get = name => root.querySelector(`[data-${name}]`);
  const controls = {}, buttons = {};
  const call = (path, method = 'GET', body) => request('/api/local-inference' + path, {signal, method, body});
  let models = [], presets = {}, state = {}, hardware, deviceList = '', enabled = false;
  let active = false, advanced = false, manual = false, pollTimer, planTimer, version = 0, polls = 0;
  let protection, llamaFitTargets = false, saving = false;
  let owned, estimate, planNote = '', queue = Promise.resolve(), working = false, hydrated = false;
  const serial = fn => {
    const operation = queue.then(() => { if (!signal.aborted) return fn(); });
    queue = operation.catch(() => {});
    return operation;
  };
  const choices = (select, values) => select.replaceChildren(...values.map(([label, value]) => new Option(label, value)));
  const fail = err => { if (!signal.aborted) get('message').textContent = err.message; };

  for (const field of fields) {
    const [key, title, , , tip, value] = field;
    const el = document.createElement('div');
    const label = document.createElement('label');
    const input = document.createElement(Array.isArray(value) || value === 'gpus' ? 'select' : 'input');
    el.className = `li-field${key === 'context' ? ' li-context' : ''}`;
    label.textContent = title; label.htmlFor = input.id = `li-${key}`; el.title = tip; input.title = tip;
    el.append(label);
    const control = controls[key] = {el, input};
    if (numeric[key]) {
      const [, min, max, ceiling, unit] = numeric[key];
      input.type = 'number'; input.required = numeric[key][0] !== null; input.min = min; if (max !== null) input.max = max;
      if (!input.required) input.placeholder = 'Engine default';
      const row = document.createElement('div'); row.className = 'li-slider';
      const slider = control.slider = document.createElement('input');
      slider.type = 'range'; slider.min = min; slider.max = ceiling; slider.setAttribute('aria-label', `${title} slider`);
      const units = document.createElement('small'); units.textContent = unit;
      row.append(slider, input, units); el.append(row);
      const limits = document.createElement('small'); limits.className = 'li-limits';
      limits.textContent = `${min.toLocaleString()}–${max === null ? 'engine default / custom' : max.toLocaleString()} ${unit}`;
      input.setAttribute('aria-describedby', limits.id = `li-${key}-limits`); el.append(limits);
      slider.oninput = () => { input.value = slider.value; sync(key); edited(key); };
      if (reserveKeys.includes(key)) slider.onchange = saveProtection;
      if (key === 'context') {
        const presetsRow = document.createElement('div'); presetsRow.className = 'li-segment'; presetsRow.setAttribute('role', 'group'); presetsRow.setAttribute('aria-label', 'Context presets');
        control.presets = [16, 32, 64, 96, 128, 256].map(k => {
          const button = document.createElement('button'); button.type = 'button'; button.textContent = `${k}K`;
          button.onclick = () => { input.value = k * 1024; sync(key); schedule(); };
          presetsRow.append(button); return [button, k * 1024];
        });
        el.append(presetsRow);
      }
    } else {
      if (value === 'gpus') input.multiple = true;
      if (typeof value === 'boolean') { input.type = 'checkbox'; el.classList.add('li-check'); }
      el.append(input);
    }
    input.oninput = () => { sync(key); edited(key); };
    if (reserveKeys.includes(key)) input.onchange = saveProtection;
    get('options').append(el);
  }

  const overrides = () => [...get('gpu-overrides').querySelectorAll('input')];
  function draft() {
    const policy = Object.fromEntries(reserveKeys.map(key => [key, controls[key].input.valueAsNumber]));
    policy.gpu_percent = {...protection?.gpu_percent};
    for (const input of overrides()) {
      if (!input.value && input.validity.valid) delete policy.gpu_percent[input.dataset.index];
      else policy.gpu_percent[input.dataset.index] = input.valueAsNumber;
    }
    return policy;
  }
  const dirty = () => !!protection && JSON.stringify(draft()) !== JSON.stringify({ram_percent: protection.ram_percent, vram_percent: protection.vram_percent, gpu_percent: protection.gpu_percent ?? {}});
  function applyProtection(policy) {
    protection = policy;
    for (const key of reserveKeys) { controls[key].input.value = policy[key]; sync(key); }
    for (const input of overrides()) input.value = policy.gpu_percent?.[input.dataset.index] ?? '';
  }
  function setOverrides() {
    get('gpu-overrides').replaceChildren(...(hardware?.gpus ?? []).map(gpu => {
      const label = document.createElement('label'); label.className = 'li-field';
      label.textContent = `GPU ${gpu.index} reserve override (%)`;
      const input = document.createElement('input');
      input.type = 'number'; input.min = 5; input.max = 50; input.step = 1;
      input.placeholder = 'Use shared percentage'; input.dataset.index = gpu.index;
      input.value = protection?.gpu_percent?.[gpu.index] ?? '';
      input.oninput = () => edited('vram_percent'); input.onchange = saveProtection;
      label.append(input); return label;
    }));
  }
  function edited(key) {
    if (!reserveKeys.includes(key)) { schedule(); return; }
    invalidate(); estimate = undefined; paint(); render();
  }
  function saveProtection() {
    if (!dirty() || saving || [...reserveKeys.map(key => controls[key].input), ...overrides()].some(input => !input.validity.valid)) return;
    const policy = draft();
    saving = true; render(); get('message').textContent = '';
    serial(async () => {
      await cancelPlan();
      applyProtection(await call('/protection', 'PUT', policy));
    }).catch(err => { applyProtection(protection); fail(err); }).finally(() => {
      saving = false; schedule();
    });
  }

  function sync(key) {
    const {input, slider, presets: shortcuts} = controls[key];
    if (slider && input.value !== '' && input.validity.valid) {
      slider.max = Math.max(Number(input.min), controls[key].ceiling ?? Math.max(numeric[key][3], Number(input.value)));
      slider.value = input.value;
    }
    for (const [button, value] of shortcuts ?? []) button.setAttribute('aria-pressed', String(Number(input.value) === value));
  }
  function read(field) {
    const [key, , , , , value] = field;
    const {input} = controls[key];
    return key === 'devices' ? [...input.selectedOptions].map(x => Number(x.value)) : typeof value === 'boolean' ? input.checked : numeric[key] ? (input.value === '' ? null : Number(input.value)) : input.value;
  }
  function options(report = false) {
    const result = {model: get('model').value};
    if (!result.model) return null;
    for (const field of fields) {
      const [key, , engine, mode] = field;
      if (reserveKeys.includes(key)) continue;
      if (engine !== 'both' && engine !== get('engine').value) continue;
      if (mode === 'manual' && !manual) { result[key] = initial(field); continue; }
      const {input} = controls[key];
      if (!input.validity.valid) {
        if (report) { advanced = true; render(); input.reportValidity(); }
        return null;
      }
      result[key] = read(field);
    }
    return result;
  }
  function fill(preset = {}) {
    const engine = get('engine').value;
    manual = fields.some(field => field[3] === 'manual' && ['both', engine].includes(field[2]) && preset[field[0]] !== undefined && JSON.stringify(preset[field[0]]) !== JSON.stringify(initial(field)));
    for (const field of fields) {
      const [key, , , , , value] = field;
      if (reserveKeys.includes(key)) continue;
      const {input, slider} = controls[key];
      if (key === 'batch') input.step = slider.step = engine === 'ninfer' ? 128 : 1;
      if (key === 'threads') {
        input.max = engine === 'ninfer' ? 256 : numeric[key][2];
        root.querySelector('#li-threads-limits').textContent = `0–${input.max} threads`;
      }
      if (key === 'kv') choices(input, (engine === 'llama' ? ['default','f16','q8_0','q4_0'] : ['default','bf16','int8','fp8']).map(x => [x,x]));
      if (key === 'experts') choices(input, (engine === 'llama' ? ['default','host'] : value).map(x => [x,x]));
      const val = preset[key] ?? initial(field);
      if (key === 'devices') setDevices(val);
      else if (typeof value === 'boolean') input.checked = val;
      else input.value = val;
      sync(key);
    }
  }
  function setDevices(selected) {
    const list = hardware?.gpus ?? [];
    const ids = new Set([...list.map(g => g.index), ...selected]);
    choices(controls.devices.input, [...ids].map(id => {
      const device = list.find(g => g.index === id);
      return [`GPU ${id}: ${device?.name ?? 'telemetry unavailable'}`, id];
    }));
    for (const option of controls.devices.input.options) option.selected = selected.includes(Number(option.value));
  }
  function selectModel() { fill(presets[get('model').value]); schedule(); }
  function selectEngine(preferred) {
    choices(get('model'), models.filter(m => m.engine === get('engine').value).map(m => [m.name, m.path]));
    if ([...get('model').options].some(o => o.value === preferred)) get('model').value = preferred;
    selectModel();
  }
  get('engine').onchange = () => selectEngine();
  get('model').onchange = selectModel;
  get('basic').onclick = () => { advanced = false; render(); };
  get('advanced').onclick = () => { advanced = true; render(); };
  get('auto').onclick = () => { if (manual) { manual = false; schedule(); } };
  get('manual').onclick = () => { if (!manual) { manual = true; schedule(); } };

  function adaptControls() {
    const selected = manual ? read(fields[1]) : [];
    const engine = get('engine').value;
    const cpuOnly = engine === 'llama' && manual && !selected.length && Number(controls.layers.input.value) === 0 && controls.kv_cpu.input.checked;
    const policy = draft();
    if (!llamaFitTargets) policy.gpu_percent = {};
    const caps = capacityLimits(hardware, selected, policy, engine);
    const gib = mib => `${(mib / 1024).toFixed(2)} GiB`;
    const lines = memoryTargets(hardware, selected, policy, engine, cpuOnly).map(({name, free, reserve}) => `${name}: ${measured(reserve) ? gib(reserve) : 'unknown'} reserved / ${measured(reserve) && measured(free) ? gib(Math.max(0, free - reserve)) : 'unknown'} allocation budget${measured(free) && measured(reserve) && free <= reserve ? ' (insufficient headroom)' : ''}`);
    if (engine === 'ninfer') lines.push('NInfer applies the largest selected GPU reserve uniformly in MiB. Allocations not reported by the planner are checked only through live telemetry.');
    if (engine === 'llama' && !llamaFitTargets) lines.push('This build does not expose native per-GPU fitting targets.');
    if (!cpuOnly && lines.length === 1 && !hardware?.gpu_source) lines.push('GPU telemetry unavailable.');
    if (['loading', 'preflight', 'ready'].includes(state.state)) lines.push('Unload the model before changing reserves.');
    const summary = lines.join(' | ');
    if (get('budget').textContent !== summary) get('budget').textContent = summary;
    for (const [key, cap] of Object.entries(caps)) {
      const control = controls[key];
      const hard = control.input.max === '' ? undefined : Number(control.input.max);
      control.ceiling = measured(cap) ? Math.min(hard ?? Infinity, Math.floor(cap)) : undefined;
      control.slider.disabled = !measured(control.ceiling) || control.ceiling <= Number(control.input.min);
      if (control.input.value === '' && measured(control.ceiling)) control.slider.max = control.ceiling;
      const limits = root.querySelector(`#li-${key}-limits`);
      limits.textContent = measured(control.ceiling) ? `Detected range: ${control.input.min} to ${control.ceiling.toLocaleString()} ${numeric[key][4]}` : 'Hardware limit unavailable; enter a value if known.';
      if (measured(control.ceiling) && control.input.value !== '' && Number(control.input.value) > control.ceiling) limits.textContent += ' Current value exceeds detected capacity.';
      sync(key);
    }
  }
  function render() {
    adaptControls();
    const engine = get('engine').value;
    for (const [key, , forEngine, mode] of fields) controls[key].el.hidden = !['both', engine].includes(forEngine) || (mode === 'advanced' && !advanced) || (mode === 'manual' && !manual);
    for (const [key, value] of Object.entries({basic: !advanced, advanced, auto: !manual, manual})) get(key).setAttribute('aria-pressed', String(value));
    const elapsed = pending(state) && state.elapsed_seconds != null ? `${state.elapsed_seconds} s` : '';
    const status = state.state === 'planned' ? 'Plan ready' : state.state;
    get('status').textContent = enabled ? [status, elapsed, state.state !== 'planned' && state.detail, state.memory_warning].filter(Boolean).join(' · ') : 'Configure local engines in server settings.';
    get('connection').textContent = state.endpoint ? `${state.endpoint} · ${state.model_id}` : 'Load a model to expose an OpenAI-compatible endpoint.';
    const missing = !enabled || !get('model').value;
    const ownedPlan = owned?.pid && state.pid === owned.pid && state.state === 'planning';
    const locked = !protection || working || saving || (busy(state) && !ownedPlan);
    get('gpu-overrides').hidden = !advanced || engine !== 'llama' || !llamaFitTargets || !hardware?.gpus?.length;
    for (const input of overrides()) input.disabled = locked;
    for (const key of reserveKeys) controls[key].input.disabled = controls[key].slider.disabled = locked;
    get('plan-note').textContent = engine === 'llama' ? 'No standalone native estimate in this build. Startup fitting and periodic monitoring cannot predict or prevent every allocation spike.' : planNote || (busy(state) ? 'Unload the model to plan again.' : 'NInfer plans automatically after settings settle.');
    for (const [name, disabled] of Object.entries({plan: missing || engine !== 'ninfer' || (busy(state) && !ownedPlan), load: missing || (busy(state) && !ownedPlan),
      unload: !busy(state), restart: !state.can_restart || (pending(state) && !ownedPlan), cancel: !pending(state), preset: missing, test: !state.endpoint, copy: !state.endpoint})) buttons[name].disabled = working || disabled || (['plan','load','restart'].includes(name) && (!protection || dirty() || saving));
  }
  function paint() { showMemory(get('hardware'), get('estimates'), hardware, estimate); }
  async function updateHardware() {
    hardware = await call('/telemetry');
    const next = JSON.stringify(hardware.gpus?.map(({index, name}) => [index, name]));
    if (next !== deviceList) { deviceList = next; setDevices(read(fields[1])); setOverrides(); }
    paint(); render();
  }
  function writeLog(text) { if (get('log').textContent !== text) get('log').textContent = text; }
  async function refresh() {
    state = await call('/status');
    const {text} = await call('/log'); writeLog(text);
    if (owned && state.pid !== owned.pid) {
      if (owned.version === version && state.state === 'planned') {
        estimate = {text, baseline: owned.baseline}; planNote = 'Native report · forecast for the current settings.';
      } else if (owned.version === version && state.state === 'error') planNote = `Native plan failed. ${state.detail || 'See engine log.'}`;
      owned = null; paint();
    }
    render();
  }
  async function cancelPlan() {
    if (!owned) return;
    state = await call('/status');
    if (state.state === 'planning' && state.pid === owned.pid) state = await call(`/cancel?planner_pid=${owned.pid}`, 'POST');
    owned = null;
  }
  function invalidate() { clearTimeout(planTimer); return ++version; }
  async function runPlan(revision) {
    if (!active || revision !== version || !protection || dirty() || saving) return;
    await cancelPlan();
    if (!active || revision !== version) return;
    const values = options();
    if (!values || get('engine').value !== 'ninfer') { planNote = values ? '' : 'Enter valid loading settings to estimate memory.'; render(); return; }
    state = await call('/status');
    if (!active || revision !== version) return;
    if (busy(state)) { planNote = 'Unload the model or wait for the active operation before planning.'; render(); return; }
    await updateHardware();
    if (!active || revision !== version) return;
    const baseline = hardware;
    state = await call('/plan', 'POST', values);
    owned = {pid: state.pid, version: revision, baseline};
    planNote = 'Running NInfer memory planner…'; render();
  }
  function schedule(delay = 550) {
    const revision = invalidate(); estimate = undefined;
    planNote = get('engine').value === 'ninfer' && (!busy(state) || owned) ? 'Waiting for settings to settle…' : '';
    paint(); render();
    if (active && enabled && (owned || (get('engine').value === 'ninfer' && get('model').value))) {
      planTimer = setTimeout(() => serial(() => runPlan(revision)).catch(err => {
        if (revision === version) { planNote = err.message; render(); }
      }), delay);
    }
  }
  for (const [name, title] of Object.entries({plan:'Run memory plan', load:'Load', unload:'Unload', restart:'Restart', cancel:'Cancel', preset:'Save preset', test:'Test connection', copy:'Copy AiderDesk settings'})) {
    const btn = buttons[name] = name === 'plan' ? get('plan') : document.createElement('button');
    btn.type = 'button'; btn.textContent = title;
    if (name !== 'plan') get(['test','copy'].includes(name) ? 'connection-actions' : 'actions').append(btn);
    if (name === 'load') btn.classList.add('li-primary');
    btn.onclick = () => {
      if (name === 'plan') { if (options(true)) schedule(0); return; }
      const values = ['load', 'preset'].includes(name) ? options(true) : undefined;
      if (values === null || working) return;
      if (['load','unload','restart','cancel'].includes(name)) invalidate();
      working = true; render(); get('message').textContent = '';
      serial(async () => {
        if (name === 'copy') {
          await navigator.clipboard.writeText(`Provider: OpenAI-compatible\nBase URL: ${state.endpoint}\nModel ID: ${state.model_id}\nAPI key: (none; use local if required)`);
          get('message').textContent = 'Connection settings copied.';
        } else if (name === 'preset') {
          await call('/preset', 'PUT', values); presets[values.model] = values;
          get('message').textContent = 'Preset saved.';
        } else if (name === 'test') {
          const result = await call('/test', 'POST');
          get('message').textContent = `Endpoint responded: ${result.data.map(m => m.id).join(', ')}`;
        } else {
          if (name === 'load' || name === 'restart') await cancelPlan();
          state = await call(`/${name}`, 'POST', values); owned = null;
          if (name === 'cancel' && !estimate) planNote = 'Operation cancelled.';
          else if (!estimate) planNote = '';
          writeLog((await call('/log')).text);
          await updateHardware();
        }
      }).catch(fail).finally(() => { working = false; render(); });
    };
  }
  async function poll() {
    if (!active || signal.aborted) return;
    try { await serial(async () => {
      if (!active) return;
      await refresh();
      if (++polls % 3 === 0 && enabled) await updateHardware();
    }); } catch (err) { fail(err); }
    if (active && !signal.aborted) { clearTimeout(pollTimer); pollTimer = setTimeout(poll, 1600); }
  }
  function pause() {
    active = false; clearTimeout(pollTimer); invalidate();
    if (!signal.aborted) serial(cancelPlan).catch(fail);
  }
  signal.addEventListener('abort', pause, {once:true});
  return {pause, async load() {
    active = true; clearTimeout(pollTimer);
    try { await serial(async () => {
      const previous = get('model').value;
      const catalog = await call('/models');
      ({models, presets, enabled} = catalog);
      llamaFitTargets = Boolean(catalog.llama_fit_targets);
      applyProtection(await call('/protection'));
      await refresh();
      if (enabled) await updateHardware();
      if (!active) return;
      if (!hydrated || !models.some(m => m.path === previous)) {
        if (!previous && !models.some(m => m.engine === get('engine').value) && models.length) get('engine').value = models[0].engine;
        hydrated = true; selectEngine(previous);
      } else if (!estimate && !busy(state)) schedule();
    }); } catch (err) { fail(err); }
    if (active && !signal.aborted) { clearTimeout(pollTimer); pollTimer = setTimeout(poll, 1200); }
  }};
}
