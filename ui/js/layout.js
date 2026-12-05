import {$} from './api.js';
import {appearanceDefaults, createAppearance} from './appearance.js';

const defaults = {...appearanceDefaults, left: 18, right: 18, library: true, display: true, focus: false,
  identity: true, session: false, appearance: false, palette: "seraphis", effects: true, timestamps: false, avatar_size: 44, measure: 82, text_size: 15, scanlines: false};
const path = '/api/settings/preferences';
const narrow = matchMedia('(max-width: 1000px)');
const sides = {left: 'library', right: 'display'};
const groups = ['identity', 'session', 'appearance'];

export function createLayout(request, signal) {
  let prefs = {...defaults}, drawer = null, returnFocus, canSave = false, changed = {}, tail = Promise.resolve();
  const appearance = createAppearance(signal, change, () => prefs);
  function closeDrawer(restore = true) {
    if (!drawer) return;
    drawer = null;
    render();
    if (restore) returnFocus?.focus();
  }
  function render() {
    for (const [side, id] of Object.entries(sides)) {
      const visible = narrow.matches ? drawer === side : !prefs.focus && prefs[id];
      $(id).hidden = !visible;
      $(`toggle-${side}`).setAttribute('aria-expanded', String(visible));
      document.documentElement.style.setProperty(`--${side}`, visible ? `${prefs[side]}%` : '0%');
      const splitter = $(`split-${side}`);
      splitter.hidden = !visible || narrow.matches;
      splitter.setAttribute('aria-valuemin', '15');
      splitter.setAttribute('aria-valuemax', '25');
      splitter.setAttribute('aria-valuenow', prefs[side]);
      splitter.setAttribute('aria-valuetext', `${prefs[side]} percent`);
    }
    $('scrim').hidden = !drawer;
    document.querySelector('.conversation').inert = Boolean(drawer);
    $('toggle-focus').setAttribute('aria-pressed', String(prefs.focus));
    document.documentElement.style.setProperty('--reading-size', `${prefs.text_size}px`);
    const root = document.documentElement;
    root.dataset.palette = prefs.palette;
    root.dataset.effects = prefs.effects && prefs.palette !== 'readable' ? 'on' : 'off';
    root.dataset.timestamps = prefs.timestamps;
    root.style.setProperty('--avatar-size', `${prefs.avatar_size}px`);
    appearance.render();
    for (const id of ['palette', 'avatar_size']) $(id).value = prefs[id];
    $('measure').value = prefs.width;
    for (const id of ['effects', 'timestamps']) $(id).checked = prefs[id];
    document.body.classList.toggle('scanlines', prefs.scanlines && root.dataset.effects === 'on');
    $('text-size').value = prefs.text_size;
    $('text-value').value = `${prefs.text_size}px`;
    $('scanlines').checked = prefs.scanlines;
  }
  function restoreGroups() {
    for (const group of groups) $(group).open = prefs[group];
  }
  function report(text = '') {
    $('pref-status').textContent = text;
    $('pref-status').hidden = !text;
  }
  function save(delta) {
    Object.assign(changed, delta);
    if (!canSave) return;
    const patch = changed;
    changed = {};
    tail = tail.then(async () => {
      if (signal.aborted) return;
      try {
        await request(path, {method: 'PATCH', body: patch, signal});
        if (!signal.aborted) report();
      } catch (error) {
        if (!signal.aborted) report(`Layout not saved: ${error.message}`);
      }
    });
  }
  function change(delta) { Object.assign(prefs, delta); render(); save(delta); }
  async function load() {
    try {
      const record = await request(path, {signal});
      if (signal.aborted) return;
      for (const group of groups) if ($(group).open !== prefs[group]) changed[group] = $(group).open;
      prefs = {...defaults, ...record.layout, ...changed};
      restoreGroups();
      canSave = true;
      if (Object.keys(changed).length) save({});
    } catch (error) {
      if (!signal.aborted) report(`Layout is temporary: ${error.message}`);
    }
    if (!signal.aborted) render();
  }
  const on = (node, event, callback) => node.addEventListener(event, callback, {signal});
  for (const [side, id] of Object.entries(sides)) {
    const button = $(`toggle-${side}`), splitter = $(`split-${side}`);
    on(button, 'click', () => {
      if (narrow.matches) {
        if (drawer === side) return closeDrawer();
        drawer = side; returnFocus = button; render();
        $(id).querySelector('button, summary').focus();
      } else change({[id]: prefs.focus || !prefs[id], focus: false});
    });
    const direction = side === 'left' ? 1 : -1;
    const clamp = value => Math.max(15, Math.min(25, Math.round(value)));
    let active = null;
    on(splitter, 'pointerdown', event => {
      if (event.button !== 0 || active !== null) return;
      active = event.pointerId;
      splitter.focus(); splitter.setPointerCapture(active);
    });
    on(splitter, 'pointermove', event => {
      if (active !== event.pointerId) return;
      const bounds = $('chat').getBoundingClientRect();
      const x = side === 'left' ? event.clientX - bounds.left : bounds.right - event.clientX;
      prefs[side] = clamp(100 * x / bounds.width); render();
    });
    on(splitter, 'lostpointercapture', event => {
      if (event.pointerId === active) { active = null; save({[side]: prefs[side]}); }
    });
    on(splitter, 'keydown', event => {
      const steps = {ArrowLeft: prefs[side] - direction, ArrowRight: prefs[side] + direction, Home: 15, End: 25};
      if (!Object.hasOwn(steps, event.key)) return;
      event.preventDefault(); change({[side]: clamp(steps[event.key])});
    });
  }
  on($('toggle-focus'), 'click', () => { closeDrawer(false); change({focus: !prefs.focus}); });
  on($('scrim'), 'click', () => closeDrawer());
  on(narrow, 'change', () => { closeDrawer(false); render(); });
  on(document, 'keydown', event => {
    if (event.key === 'Escape' && drawer) { event.preventDefault(); closeDrawer(); }
  });
  for (const group of groups) on($(group), 'toggle', () => {
    if ($(group).open !== prefs[group]) change({[group]: $(group).open});
  });
  on($('text-size'), 'input', () => { prefs.text_size = Number($('text-size').value); render(); });
  on($('text-size'), 'change', () => save({text_size: prefs.text_size}));
  for (const id of ['avatar_size']) {
    on($(id), 'input', () => { prefs[id] = Number($(id).value); render(); });
    on($(id), 'change', () => save({[id]: prefs[id]}));
  }
  on($('measure'), 'input', () => { prefs.width = Number($('measure').value); render(); });
  on($('measure'), 'change', () => save({width: prefs.width}));
  on($('palette'), 'change', () => change({palette: $('palette').value}));
  for (const id of ['timestamps', 'effects']) on($(id), 'change', () => change({[id]: $(id).checked}));
  on($('scanlines'), 'change', () => change({scanlines: $('scanlines').checked}));
  signal.addEventListener('abort', () => {
    document.body.classList.remove('scanlines'); report();
  }, {once: true});
  restoreGroups();
  render();
  return {load, closeDrawer};
}
