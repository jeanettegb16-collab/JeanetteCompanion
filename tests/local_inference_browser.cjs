// Node 22+ and an existing Chromium/Edge. No external packages or model loading.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const {setTimeout: wait} = require('node:timers/promises');
const root = path.resolve(__dirname, '../ui');

async function fixture() {
  const q = selector => document.querySelector(selector);
  const check = (pass, label) => { if (!pass) throw new Error(label); };
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async (predicate, label) => {
    for (let i = 0; i < 160; i++) { if (predicate()) return; await wait(35); }
    throw new Error(`Timed out: ${label}`);
  };
  const edit = (selector, value) => { const el = q(selector); el.value = value; el.dispatchEvent(new Event('input')); };
  const engine = value => { q('[data-engine]').value = value; q('[data-engine]').dispatchEvent(new Event('change')); };
  const calls = [];
  let state = {state: 'idle'}, seq = 0, policy = {ram_percent:25,vram_percent:15,gpu_percent:{}};
  const {createLocalInference, capacityLimits} = await import(new URL('/js/local-inference.js', location.href).href);
  for (const [count, vram, ram, threads] of [[1,8192,16384,8],[2,24576,65536,16],[4,32768,262144,128],[0,0,16384,4]]) {
    const hw = {cpu_threads:threads, ram:{total_mib:ram, free_mib:ram / 2}, gpus:Array.from({length:count}, (_, index) => ({index,total_mib:vram,free_mib:vram / 2}))};
    const caps = capacityLimits(hw, [], policy, 'ninfer');
    check(caps.threads === threads && caps.expert_host === ram / 4, `RAM and CPU bounds for ${count} GPUs`);
    check(caps.expert_cache === (count ? vram / 2 - Math.ceil(vram * 0.15) : undefined), `Dedicated VRAM bounds for ${count} GPUs`);
  }
  check(capacityLimits({gpus:[{index:0,total_mib:8192,free_mib:null}]}, [], policy, 'ninfer').expert_cache === undefined, 'WDDM missing counters are not zero');
  const workspace = createLocalInference(async (url, options) => {
    const [route, params] = url.split('/').at(-1).split('?');
    const data = options.body ?? null;
    check(data === null || typeof data === 'object', 'shared API expects an object, not pre-serialized JSON');
    calls.push([route, data]);
    switch (route) {
      case 'models': return {enabled: true, llama_fit_targets: true, presets: {}, models: [{engine:'ninfer', path:'test', name:'Fixture'}, {engine:'llama', path:'gguf', name:'GGUF'}]};
      case 'protection': if (data) policy = data; return policy;
      case 'status': return state;
      case 'log': return {text: 'INFO device 0 | weights 7.81 GiB | state 74.7 MiB | workspace 3.68 GiB\nINFO host | 7.03 GiB of pinned weights\nINFO capacity | KV 4,096 tokens, fp8, explicit | runtime 7.21 GiB | free 10.2 GiB'};
      case 'telemetry': return {gpus: [{index: 0, name: 'Fixture GPU', used_mib: 1024, total_mib: 24576, free_mib: 23552}], ram: {total_mib: 65536, free_mib: 50000}};
      case 'cancel':
        check(params === `planner_pid=${state.pid}` && state.state === 'planning', 'cancel must target planner PID');
        return state = {state: 'idle'};
      case 'plan': await wait(220); return state = {state:'planning', pid: ++seq};
      case 'load': return state = {state:'ready', pid: 77, endpoint:'http://127.0.0.1:8080/v1', model_id:'test'};
      case 'unload': return state = {state:'idle'};
      case 'preset': return {saved: true};
      default: throw new Error(`Unexpected ${route}`);
    }
  }, new AbortController().signal);
  await workspace.load();
  const number = '#li-context', slider = '[aria-label="Context length slider"]';
  const clickText = text => [...document.querySelectorAll('button')].find(b => b.textContent === text).click();
  check(q('[data-hardware]').querySelectorAll('meter').length === 2, 'live VRAM and RAM bars');
  clickText('96K');
  check(q(number).value === '98304' && q(slider).value === '98304', '96K synchronizes both controls');
  edit(number, 300001);
  check(q(slider).value === '300001', 'exact custom context synchronizes slider');
  edit(slider, 32001);
  check(q(number).value === '32001', 'slider synchronizes numeric input');
  const plans = () => calls.filter(([r]) => r === 'plan');
  await until(() => plans().length === 1, 'debounced plan');
  clickText('32K');
  await until(() => plans().length === 2 && state.pid === 2, 'cancel stale in-flight plan and replace it');
  check(plans()[0][1].context === 32001 && plans()[1][1].context === 32768, 'only settled inputs reach planner');
  check(calls.filter(([r]) => r === 'cancel').length === 1, 'one targeted cancellation');
  state = {state:'planned'};
  await until(() => q('[data-estimates]').textContent.includes('bytes not reported'), 'only native breakdown rendered');
  clickText('Manual'); q('#li-devices').options[0].selected = true; clickText('Auto allocation');
  clickText('Advanced'); edit('#li-batch', 256); clickText('Basic'); clickText('Save preset');
  await until(() => calls.some(([r]) => r === 'preset'), 'preset save');
  const preset = calls.find(([r]) => r === 'preset')[1];
  check(preset.devices.length === 0 && preset.batch === 256, 'Auto applies defaults; Basic preserves advanced settings');
  clickText('Manual');
  check(q('#li-devices').options[0].selected, 'manual draft is retained');
  clickText('Load');
  await until(() => state.state === 'ready', 'load flow');
  clickText('64K');
  await wait(800);
  check(plans().length === 2 && calls.filter(([r]) => r === 'cancel').length === 1, 'model is not stopped or replanned');
  check(q('[data-connection]').textContent.includes('/v1'), 'endpoint shown');
  clickText('Unload'); await until(() => state.state === 'idle', 'unload flow');
  engine('llama');
  await wait(650);
  check(q('[data-plan-note]').textContent.includes('No standalone') && plans().length === 2, 'no invented llama estimates');
  clickText('Advanced');
  edit('#li-ram_percent', 31); q('#li-ram_percent').dispatchEvent(new Event('change'));
  await until(() => policy.ram_percent === 31, 'save RAM percentage');
  edit('[data-gpu-overrides] input', 22); q('[data-gpu-overrides] input').dispatchEvent(new Event('change'));
  await until(() => policy.gpu_percent?.[0] === 22, 'save per-GPU percentage');
  check(q('[data-budget]').textContent.includes('5.28 GiB reserved'), 'per-GPU budget shown');
  check(q('[aria-label="System RAM reserve slider"]').value === '31', 'RAM percentage slider sync');
  workspace.pause();
  return true;
}

async function nativeFixture() {
  const q = selector => document.querySelector(selector);
  const {createApi} = await import(new URL('/js/api.js', location.href).href);
  const {createLocalInference} = await import(new URL('/js/local-inference.js', location.href).href);
  const request = createApi('', () => {});
  const prefix = '/api/local-inference';
  const validation = await request(`${prefix}/plan`, {method:'POST', body:{context:1}}).catch(err => err);
  if (validation.status !== 422 || !validation.message.includes('context:') || !validation.message.includes('model:')) throw new Error('Expected actionable validation');
  const plans = [];
  const workspace = createLocalInference((url, options) => {
    if (url.endsWith('/plan')) plans.push(options.body.context);
    return request(url, options);
  }, new AbortController().signal);
  const ready = async expected => {
    for (let i = 0; i < 200; i++) {
      const note = q('[data-plan-note]').textContent;
      if (plans.length === expected && q('[data-estimates]').textContent.includes('reported allocations')) return;
      if (/failed|HTTP |Error:/i.test(note)) throw new Error(note);
      await new Promise(resolve => setTimeout(resolve, 200));
    }
    throw new Error(`Native plan did not render: ${q('[data-plan-note]').textContent}; ${q('[data-status]').textContent}`);
  };
  try {
    await workspace.load();
    const hardware = await request(`${prefix}/telemetry`);
    const policy = await request(`${prefix}/protection`);
    const ram = hardware.ram;
    const reserve = Math.ceil(ram?.total_mib * policy.ram_percent / 100);
    if ((ram?.available_mib ?? ram?.free_mib) <= reserve) {
      for (let i = 0; i < 50; i++) {
        if (/RAM: .* available; .* reserved/.test(q('[data-plan-note]').textContent)) {
          if (!q('[data-budget]').textContent.includes('insufficient headroom')) throw new Error('Missing budget warning');
          return {blocked: 'RAM reserve enforced before native planning'};
        }
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      throw new Error('Missing RAM reserve preflight error');
    }
    await ready(1);
    const slider = q('[aria-label="Context length slider"]');
    slider.value = Number(slider.value) + 128;
    slider.dispatchEvent(new Event('input'));
    await ready(2);
    q('[data-plan]').click();
    await ready(3);
    if (plans[1] !== Number(q('#li-context').value) || !q('[data-budget]').textContent.includes('GiB reserved')) throw new Error('Incorrect native context or missing reserve readout');
    return {plans, allocations: q('[data-estimates]').querySelectorAll('h4').length};
  } finally { workspace.pause(); }
}

(async () => {
  const native = process.env.COMPANION_NATIVE_PLAN === '1';
  if (native && !process.env.COMPANION_TEST_TOKEN) throw new Error('Set COMPANION_TEST_TOKEN for the local server on port 8600');
  const executable = process.env.COMPANION_CHROMIUM || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : 'chromium');
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'companion-local-browser-'));
  const server = http.createServer(async (req, res) => {
    if (req.url === '/') {
      res.setHeader('Content-Type', 'text/html');
      return res.end('<meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/css/terminal.css"><link rel="stylesheet" href="/css/local-inference.css"><main id="local-inference"></main>');
    }
    if (native && /^\/api\/local-inference\/(models|protection|status|telemetry|log|plan|cancel)(\?planner_pid=\d+)?$/.test(req.url)) {
      try {
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const upstream = await fetch(`http://127.0.0.1:8600${req.url}`, {
          method:req.method, headers:{'X-Auth-Token':process.env.COMPANION_TEST_TOKEN, 'Content-Type':'application/json'},
          body:chunks.length ? Buffer.concat(chunks) : undefined,
        });
        res.writeHead(upstream.status, {'Content-Type':'application/json'});
        return res.end(await upstream.text());
      } catch { res.writeHead(502); return res.end(); }
    }
    if (!/^\/(css|js)\/[\w.-]+$/.test(req.url)) { res.statusCode = 404; return res.end(); }
    try {
      const data = await fs.readFile(path.join(root, req.url));
      res.setHeader('Content-Type', req.url.endsWith('.js') ? 'text/javascript' : 'text/css'); res.end(data);
    } catch { res.statusCode = 404; res.end(); }
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const browser = spawn(executable, ['--headless', '--disable-gpu', '--no-first-run', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', `--user-data-dir=${dir}`, 'about:blank'], {stdio:'ignore'});
  browser.on('error', err => { console.error(err.message); });
  let ws;
  try {
    let port;
    for (let i = 0; i < 80 && !port; i++) {
      try { port = (await fs.readFile(path.join(dir, 'DevToolsActivePort'), 'utf8')).split('\n')[0]; } catch { await wait(100); }
    }
    assert.ok(port, 'browser debugger started');
    const tabs = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    const tab = tabs.find(target => target.type === 'page' && target.url === 'about:blank');
    assert.ok(tab, 'isolated browser page exists');
    ws = new WebSocket(tab.webSocketDebuggerUrl);
    await once(ws, 'open');
    let id = 0;
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      const current = ++id;
      const timer = setTimeout(() => { ws.removeEventListener('message', receive); reject(new Error(`${method} timed out`)); }, native && method === 'Runtime.evaluate' ? 125000 : 14000);
      function receive(event) {
        const msg = JSON.parse(event.data); if (msg.id !== current) return;
        clearTimeout(timer); ws.removeEventListener('message', receive);
        if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result);
      }
      ws.addEventListener('message', receive); ws.send(JSON.stringify({id:current, method, params}));
    });
    const evaluate = async expression => {
      const result = await send('Runtime.evaluate', {expression, awaitPromise:true, returnByValue:true});
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      return result.result.value;
    };
    const url = `http://127.0.0.1:${server.address().port}/`;
    await send('Page.navigate', {url});
    for (let i = 0; i < 60 && !(await evaluate(`location.href === '${url}' && !!document.querySelector('main')`)); i++) await wait(50);
    if (native) {
      console.log('Native planner browser smoke:', await evaluate(`(${nativeFixture})()`));
      return;
    }
    assert.equal(await evaluate(`(${fixture})()`), true);
    for (const width of [1260, 375]) {
      await send('Emulation.setDeviceMetricsOverride', {width, height:900, deviceScaleFactor:1, mobile:false});
      const layout = await evaluate(`(() => { const panels = [...document.querySelector('.li-grid').children].map(el => el.getBoundingClientRect()); return {sideBySide: panels[0].top === panels[1].top, fits: document.documentElement.scrollWidth <= innerWidth}; })()`);
      assert.deepEqual(layout, {sideBySide: width > 1000, fits:true});
      if (process.env.COMPANION_SCREENSHOTS) {
        const {data} = await send('Page.captureScreenshot', {format:'png'});
        await fs.mkdir(process.env.COMPANION_SCREENSHOTS, {recursive:true});
        await fs.writeFile(path.join(process.env.COMPANION_SCREENSHOTS, `local-inference-${width}.png`), Buffer.from(data, 'base64'));
      }
    }
    console.log('Local Inference browser smoke passed (desktop and 375px).');
  } finally {
    ws?.close();
    if (browser.pid && browser.exitCode === null) { browser.kill(); await once(browser, 'exit'); }
    server.close();
    await fs.rm(dir, {recursive:true, force:true, maxRetries:3}).catch(() => {});
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
