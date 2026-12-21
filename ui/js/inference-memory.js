const gib = mib => `${(mib / 1024).toFixed(1)} GiB`;
const known = Number.isFinite;
const append = (root, tag, text, cls) => {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  root.append(el);
  return el;
};
const sizes = '(\\d[\\d,.]*)\\s*(GiB|MiB|KiB|B)';
const units = {GiB: 1024, MiB: 1, KiB: 1 / 1024, B: 1 / 1048576};
const mib = match => Number(match[1].replaceAll(',', '')) * units[match[2]];

export function parseNativeReport(text) {
  const devices = new Map();
  let host, kv, runtime, free;
  for (const line of text.split(/\r?\n/)) {
    const dev = line.match(/\bdevice (\d+)\s*\|(.+)/);
    if (dev) {
      const parts = {};
      for (const value of dev[2].matchAll(new RegExp(`(?:^|\\|)\\s*(weights|state|workspace|expert cache|KV(?: cache)?)\\s+${sizes}`, 'gi'))) {
        parts[value[1].toLowerCase()] = mib(value.slice(1));
      }
      if (Object.keys(parts).length) devices.set(Number(dev[1]), parts);
    }
    const pinned = line.match(new RegExp(`\\bhost\\s*\\|\\s*${sizes} of pinned weights`));
    if (pinned) host = mib(pinned);
    const capacity = line.match(/\bcapacity\s*\|\s*(KV [^|]+)/);
    if (capacity) {
      kv = capacity[1].trim();
      const size = label => {
        const hit = line.match(new RegExp(`\\|\\s*${label} ${sizes}`));
        return hit ? mib(hit) : undefined;
      };
      runtime = size('runtime'); free = size('free');
    }
  }
  return {devices, host, kv, runtime, free};
}

function memoryBar(root, title, used, total, available, label) {
  append(root, 'h4', title);
  if (!known(used) || !known(total) || total <= 0) {
    append(root, 'p', [known(total) && `${gib(total)} total`, known(used) && `${gib(used)} used`, known(available) && `${gib(available)} ${label}`].filter(Boolean).join(' / ') || 'Telemetry unavailable', 'li-note');
    return;
  }
  append(root, 'strong', `${gib(used)} / ${gib(total)}`, 'li-reading');
  const meter = append(root, 'meter', '', 'li-meter');
  meter.min = 0; meter.max = total; meter.value = used;
  meter.high = total * .90; meter.optimum = 0;
  meter.setAttribute('aria-label', `${title} system usage`);
  append(root, 'small', known(available) ? `${gib(available)} ${label} (system-wide)` : `${label} telemetry unavailable`, 'li-note');
  if (used / total >= .90) append(root, 'small', 'Low memory headroom', 'li-warning');
}

export function showMemory(actual, forecast, hardware, estimate) {
  actual.replaceChildren(); forecast.replaceChildren();
  const ram = hardware?.ram;
  for (const gpu of hardware?.gpus ?? []) {
    memoryBar(actual, `GPU ${gpu.index} / ${gpu.name} / Dedicated VRAM`, gpu.used_mib, gpu.total_mib, gpu.free_mib, 'free');
    append(actual, 'small', known(gpu.shared_used_mib) ? `Shared GPU memory in use: ${gib(gpu.shared_used_mib)}` : 'Shared GPU memory unavailable; not included in dedicated VRAM.', 'li-note');
  }
  if (!hardware?.gpus?.length) append(actual, 'p', hardware?.gpu_source ? 'No NVIDIA GPUs detected' : 'NVIDIA GPU inventory unavailable', 'li-note');
  const availableRam = ram?.available_mib ?? ram?.free_mib;
  memoryBar(actual, 'System RAM / OS-visible physical memory', known(availableRam) && known(ram?.total_mib) ? ram.total_mib - availableRam : undefined, ram?.total_mib, availableRam, 'available');
  if (known(ram?.process_mib)) append(actual, 'p', `Managed process working set: ${gib(ram.process_mib)} (included in system RAM)`, 'li-note');
  if (hardware?.external?.length) append(actual, 'p', `External engines: ${hardware.external.map(process => process.ProcessName).join(', ')}`, 'li-note');
  if (!estimate) return;
  const {devices, host, kv, runtime, free} = parseNativeReport(estimate.text);
  for (const [id, parts] of devices) {
    append(forecast, 'h4', `GPU ${id} · reported allocations`);
    const values = Object.entries(parts).map(([key, value]) => `${key} ${gib(value)}`);
    append(forecast, 'p', values.join(' · '), 'li-note');
    const baseline = estimate.baseline?.gpus?.find(g => g.index === id);
    const available = baseline?.free_mib;
    const subtotal = Object.values(parts).reduce((a, b) => a + b, 0);
    if (known(baseline?.total_mib) && baseline.total_mib > 0) {
      const meter = append(forecast, 'meter', '', 'li-meter');
      meter.max = baseline.total_mib; meter.value = subtotal;
      meter.setAttribute('aria-label', `GPU ${id} reported allocations of dedicated capacity (partial)`);
    }
    if (known(available)) {
      append(forecast, 'small', `${gib(available)} dedicated VRAM free before planning.`, 'li-note');
      if (subtotal > available) append(forecast, 'small', 'Reported allocations exceed pre-plan dedicated VRAM.', 'li-warning');
    }
  }
  if (known(host)) {
    append(forecast, 'p', `Host pinned weights: ${gib(host)} (not total RAM)`, 'li-note');
    const ramBaseline = estimate.baseline?.ram;
    const freeRam = ramBaseline?.available_mib ?? ramBaseline?.free_mib;
    if (known(freeRam) && host > freeRam) append(forecast, 'small', 'Pinned weights exceed pre-plan available RAM.', 'li-warning');
  }
  if (kv) append(forecast, 'p', `${kv}${[...devices.values()].some(p => 'kv cache' in p || 'kv' in p) ? '' : ' · bytes not reported'}`, 'li-note');
  if (known(runtime) || known(free)) append(forecast, 'p', `Native capacity report: ${[known(runtime) && `runtime ${gib(runtime)}`, known(free) && `free ${gib(free)}`].filter(Boolean).join(' · ')}`, 'li-note');
  if (!devices.size && !known(host) && !kv && !known(runtime) && !known(free)) append(forecast, 'p', 'No recognized allocation breakdown. See the native report below.', 'li-note');
}
