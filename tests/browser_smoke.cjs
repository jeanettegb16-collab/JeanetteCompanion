// Run with Node 20+, playwright-core, a local Chromium/Edge and the project virtualenv.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const path = require('node:path');
const {chromium} = require('playwright-core');

const token = 'browser-fixture-token';
const root = path.resolve(__dirname, '..');
const python = process.env.COMPANION_TEST_PYTHON || (process.platform === 'win32' ? './venv/Scripts/python.exe' : './venv/bin/python');
const shots = process.env.COMPANION_SCREENSHOTS;
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const visible = locator => locator.waitFor({state: 'visible'});

async function check(page, predicate, arg) {
  await page.waitForFunction(predicate, arg, {timeout: 5000});
}
function hit(page, id) { return page.locator(`#${id}`); }
async function capture(page, name) {
  if (shots) await page.screenshot({path: path.join(shots, `${name}.png`), animations: 'disabled'});
}
async function width(page) {
  return page.locator('.conversation').evaluate(el => Math.round(el.clientWidth / innerWidth * 100));
}

async function run() {
  const server = spawn(python, ['-u', 'tests/browser_fixture.py'], {cwd: root, stdio: ['pipe', 'pipe', 'inherit']});
  let browser;
  try {
    const port = await new Promise((resolve, reject) => {
      let output = '';
      const timeout = setTimeout(() => reject(new Error(`Fixture startup timeout: ${output}`)), 10000);
      server.stdout.on('data', chunk => {
        output += chunk;
        const match = /FIXTURE_PORT=(\d+)/.exec(output);
        if (match) { clearTimeout(timeout); resolve(match[1]); }
      });
      server.once('error', error => { clearTimeout(timeout); reject(error); });
      server.once('exit', code => { clearTimeout(timeout); reject(new Error(`Fixture exited: ${code}`)); });
    });
    const base = `http://127.0.0.1:${port}`;
    for (let i = 0; i < 40; i++) {
      if (await fetch(`${base}/health`).then(r => r.ok).catch(() => false)) break;
      await pause(100);
    }
    browser = await chromium.launch(process.env.COMPANION_BROWSER ? {executablePath: process.env.COMPANION_BROWSER} : {});
    if (shots) await fs.mkdir(shots, {recursive: true});
    const page = await browser.newPage({viewport: {width: 1440, height: 900}});
    const external = [], errors = [];
    page.on('request', request => { if (!request.url().startsWith(`${base}/`) && !request.url().startsWith('blob:')) external.push(request.url()); });
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => route.request().url().startsWith(`${base}/`) ? route.continue() : route.abort());
    await page.addInitScript(() => { if (!sessionStorage.getItem('seeded')) { localStorage.setItem('jc_token', 'legacy'); sessionStorage.setItem('seeded', '1'); } });
    await page.goto(base);
    await visible(hit(page, 'unlock-title'));
    assert.equal(await page.evaluate(() => localStorage.getItem('jc_token')), null);
    await hit(page, 'token').fill('invalid'); await hit(page, 'unlock-button').click();
    await page.getByText('Token rejected or missing.').waitFor();
    await hit(page, 'token').fill(token); await hit(page, 'unlock-button').click();
    await visible(hit(page, 'draft'));
    assert.equal(await page.evaluate(() => sessionStorage.getItem('jc_session_token')), token);
    assert.equal(await page.evaluate(() => Object.values(localStorage).length), 0);
    const long = () => page.locator('[data-thread=fixture-long]');
    const short = () => page.locator('[data-thread=fixture-short]');
    await long().click();
    await check(page, () => document.querySelectorAll('#messages article').length === 24);
    await check(page, () => document.querySelector('#art').naturalWidth === 240);
    const desktop = await width(page); assert.ok(desktop >= 60 && desktop <= 70, desktop);
    const scroll = await page.locator('#log').evaluate(el => ({h: el.clientHeight, sh: el.scrollHeight, top: el.scrollTop}));
    assert.ok(scroll.sh > scroll.h * 2 && scroll.top > 0, JSON.stringify(scroll));
    const composer = await hit(page, 'draft').boundingBox();
    assert.ok(composer.y + composer.height < 900, 'composer is visible while history scrolls');
    for (const id of ['library', 'display', 'log']) assert.equal(await hit(page, id).evaluate(el => getComputedStyle(el).overflowY), 'auto');
    await capture(page, '01-desktop-1440-default');

    await hit(page, 'split-left').focus(); await page.keyboard.press('ArrowRight');
    assert.equal(await hit(page, 'split-left').getAttribute('aria-valuenow'), '19');
    const splitter = await hit(page, 'split-right').boundingBox();
    await page.mouse.move(splitter.x + 3, splitter.y + 80); await page.mouse.down();
    await page.mouse.move(splitter.x - 55, splitter.y + 80, {steps: 5}); await page.mouse.up();
    const right = await hit(page, 'split-right').getAttribute('aria-valuenow');
    assert.ok(Number(right) > 18, right);
    await page.locator('#appearance summary').click();
    await hit(page, 'text-size').focus(); await page.keyboard.press('ArrowRight');
    await check(page, () => getComputedStyle(document.querySelector('.message p')).fontSize === '16px');
    await hit(page, 'scanlines').check();
    await check(page, () => document.body.classList.contains('scanlines'));
    await page.setViewportSize({width: 1280, height: 720});
    await capture(page, '02-desktop-1280-resized');
    await page.emulateMedia({reducedMotion: 'reduce'});
    assert.equal(await page.evaluate(() => getComputedStyle(document.body, '::after').display), 'none');
    await page.emulateMedia({reducedMotion: 'no-preference'});
    await hit(page, 'toggle-right').click(); assert.equal(await hit(page, 'display').isVisible(), false);
    await hit(page, 'toggle-right').click(); await visible(hit(page, 'display'));
    await hit(page, 'toggle-focus').click();
    assert.ok(await width(page) >= 99);
    await capture(page, '03-desktop-1280-focus');
    await check(page, async expected => {
      const r = await fetch('/api/settings/preferences', {headers: {'X-Auth-Token': sessionStorage.getItem('jc_session_token')}});
      const {layout} = await r.json();
      return layout.focus && layout.left === 19 && layout.right === expected && layout.text_size === 16 && layout.scanlines;
    }, Number(right));
    await page.reload(); await visible(hit(page, 'draft'));
    await check(page, () => document.querySelector('#toggle-focus').getAttribute('aria-pressed') === 'true');
    await hit(page, 'toggle-focus').click();
    assert.equal(await hit(page, 'split-left').getAttribute('aria-valuenow'), '19');
    assert.equal(await hit(page, 'split-right').getAttribute('aria-valuenow'), right);

    await long().click(); await check(page, () => document.querySelector('#thread-label').textContent === 'fixture-long');
    // Delay a GET before switching to another thread; an older response must not win.
    let releaseOpen, signalOpen;
    const enteredOpen = new Promise(resolve => { signalOpen = resolve; });
    const delayedOpen = new Promise(resolve => { releaseOpen = resolve; });
    await page.route('**/api/threads/fixture-long', async route => {
      signalOpen(); await delayedOpen; await route.continue().catch(() => {});
    });
    await long().click(); await enteredOpen;
    await short().click(); await check(page, () => document.querySelector('#thread-label').textContent === 'fixture-short');
    releaseOpen(); await pause(100);
    assert.equal(await hit(page, 'thread-label').textContent(), 'fixture-short');
    await page.unroute('**/api/threads/fixture-long');
    await page.getByRole('button', {name: 'Inference', exact: true}).click();
    await page.locator('#provider-models option[value=fixture-model]').waitFor({state: 'attached'});
    await hit(page, 'provider-models').selectOption('fixture-model');
    await page.getByRole('button', {name: 'Save settings'}).click();
    await page.getByText('Saved.', {exact: true}).waitFor();
    await hit(page, 'provider-test').click(); await page.getByText('Chat reply received.', {exact: true}).waitFor();
    await capture(page, '04-inference-setup');
    await page.getByRole('button', {name: 'Chat', exact: true}).click();
    await hit(page, 'draft').fill('Test fixture continuation'); await hit(page, 'draft').press('Enter');
    await page.getByText('signal acknowledged', {exact: true}).waitFor();
    assert.equal(await page.locator('#messages img').count(), 0);
    assert.equal(await hit(page, 'character').inputValue(), 'beacon');
    // A late successful POST may persist on the backend but cannot change the active view.
    let releaseSend, signalSend;
    const enteredSend = new Promise(resolve => { signalSend = resolve; });
    const delayedSend = new Promise(resolve => { releaseSend = resolve; });
    await page.route('**/api/chat', async route => {
      const response = await route.fetch(); signalSend(); await delayedSend; await route.fulfill({response});
    });
    await hit(page, 'draft').fill('Delayed send'); await hit(page, 'draft').press('Enter'); await enteredSend;
    await long().click(); await check(page, () => document.querySelector('#thread-label').textContent === 'fixture-long');
    releaseSend(); await check(page, () => document.querySelector('#generation-indicator').textContent === 'Idle');
    assert.equal(await hit(page, 'thread-label').textContent(), 'fixture-long');
    assert.equal(await page.locator('#messages article').count(), 24);
    await page.unroute('**/api/chat');
    await hit(page, 'new-chat').click();
    await hit(page, 'character').selectOption('');
    await hit(page, 'draft').fill('Raw first line');
    await hit(page, 'draft').press('Shift+Enter');
    await hit(page, 'draft').press('End');
    await page.keyboard.insertText('Raw second line');
    assert.equal(await hit(page, 'draft').inputValue(), 'Raw first line\nRaw second line');
    await hit(page, 'draft').press('Enter');
    await page.getByText('signal acknowledged', {exact: true}).waitFor();
    assert.equal(await hit(page, 'thread-label').textContent(), 'NEW SESSION');
    await long().click();
    await check(page, () => document.querySelectorAll('#messages article').length === 24 && document.querySelector('#art').naturalWidth === 240);

    await page.setViewportSize({width: 390, height: 844});
    assert.ok(await width(page) >= 99);
    await hit(page, 'toggle-right').click(); await visible(hit(page, 'display'));
    await capture(page, '05-narrow-display-drawer');
    await page.keyboard.press('Escape');
    assert.equal(await hit(page, 'display').isVisible(), false);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'toggle-right');
    await capture(page, '06-narrow-chat');
    await hit(page, 'lock').click(); await visible(hit(page, 'unlock-title'));
    assert.equal(await page.evaluate(() => sessionStorage.getItem('jc_session_token')), null);
    assert.equal(await page.locator('#messages article').count(), 0);
    assert.deepEqual(external, []); assert.deepEqual(errors, []);
    console.log(`Browser smoke passed (${browser.version()}), 1440×900 / 1280×720 / 390×844; default Chat ${desktop}% wide`);
  } finally {
    try { await browser?.close(); } finally {
      if (server.exitCode === null && server.pid) {
        server.stdin.end();
        const kill = setTimeout(() => server.kill(), 4000);
        await once(server, 'exit'); clearTimeout(kill);
      }
    }
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
