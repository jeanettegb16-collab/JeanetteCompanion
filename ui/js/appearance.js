import {$} from './api.js';

const ranges = {
  width: ['Conversation width (%)', 55, 100, 98, '--measure', '%'],
  spacing: ['Message spacing (px)', 4, 36, 12, '--message-space', 'px'],
  composer_height: ['Composer height (px)', 48, 200, 64, '--compose-height', 'px'],
  text_size: ['Message font size (px)', 13, 21, 15],
  heading_size: ['Heading size (px)', 17, 32, 22, '--heading-size', 'px'],
  editor_size: ['Editor size (px)', 13, 24, 15, '--editor-size', 'px'],
  leading: ['Line height (%)', 125, 220, 162, '--reading-leading', '%'],
  tracking: ['Letter spacing (tenths of a px)', 0, 12, 0, '--tracking-step', ''],
  left: ['Library width (%)', 15, 25, 18],
  right: ['Dossier width (%)', 15, 25, 18],
  glow: ['Phosphor glow (%)', 0, 100, 70, '--glow-level', '%'],
  scan_depth: ['Scanline intensity (%)', 0, 100, 45, '--scan-level', '%'],
  vignette: ['Vignette intensity (%)', 0, 100, 25, '--vignette-level', '%']
};
const fonts = {mono: 'var(--mono)', courier: '"Courier New", monospace', system: 'system-ui, sans-serif'};
const effects = {scanlines: 'Scanlines', roll: 'Rolling scan bar', fringe: 'Chromatic fringe', glitch: 'Glitch motion', art_filter: 'Tint dossier artwork', timestamps: 'Message timestamps'};
const colors = {base: 'Main background', panel: 'Panel background', header: 'Header background', phosphor: 'Primary accent', secondary: 'Secondary accent', ink: 'General text', 'user-bg': 'User background', 'assistant-bg': 'Assistant background', 'user-text': 'User text', 'assistant-text': 'Assistant text', 'user-name': 'User speaker name', 'assistant-name': 'Assistant speaker name', rule: 'Borders', 'avatar-frame': 'Avatar frame', frame: 'Dossier frame'};
export const appearanceDefaults = {font: 'mono', colors: {}, ...Object.fromEntries(Object.entries(ranges).map(([id, item]) => [id, item[3]])), roll: false, glitch: false, fringe: false, art_filter: false};

export function createAppearance(signal, change, get) {
  const root = document.documentElement, host = $('appearance-config');
  const on = (el, event, fn) => el.addEventListener(event, fn, {signal});
  const node = (tag, text = '') => Object.assign(document.createElement(tag), {textContent: text});
  host.replaceChildren();
  const apply = node('button', 'Apply Seraphis reference theme');
  on(apply, 'click', () => change({palette: 'seraphis', effects: true, glow: 70, vignette: 25, scanlines: true, scan_depth: 45}));
  const palette = $('palette').cloneNode(true); palette.removeAttribute('id');
  const paletteLabel = node('label', 'Palette'); paletteLabel.append(palette);
  on(palette, 'change', () => change({palette: palette.value}));
  host.append(apply, paletteLabel, node('p', 'Custom colors are retained when switching presets. Changes preview immediately and save automatically.'));
  function group(title) {
    const details = node('details'), grid = node('div'); grid.className = 'appearance-grid';
    details.append(node('summary', title), grid); host.append(details); return grid;
  }
  const geometry = group('Type and layout'), crt = group('CRT and timestamps'), swatches = group('Custom palette');
  const family = node('select');
  for (const [id, label] of Object.entries({mono: 'Readable monospace', courier: 'Courier New', system: 'System sans-serif'})) family.add(new Option(label, id));
  const familyLabel = node('label', 'Conversation font'); familyLabel.append(family); geometry.append(familyLabel);
  on(family, 'change', () => change({font: family.value}));
  const controls = {};
  for (const [id, [title, min, max]] of Object.entries(ranges)) {
    const label = node('label', title), slider = node('input'), number = node('input');
    const row = node('span'); row.className = 'appearance-range';
    for (const [input, type] of [[slider, 'range'], [number, 'number']]) {
      Object.assign(input, {type, min, max}); input.setAttribute('aria-label', `${title}${type === 'number' ? ' value' : ''}`);
      on(input, 'input', () => {
        if (input.value !== '' && input.validity.valid) {
          get()[id] = Number(input.value);
          controls[id].forEach(other => { if (other !== input) other.value = input.value; });
          preview();
        }
      });
      on(input, 'change', () => change({[id]: get()[id]}));
    }
    row.append(slider, number); label.append(row); controls[id] = [slider, number];
    (['glow', 'scan_depth', 'vignette'].includes(id) ? crt : geometry).append(label);
  }
  const switches = {};
  for (const [id, title] of Object.entries(effects)) {
    const label = node('label', title), input = switches[id] = node('input'); input.type = 'checkbox'; label.className = 'check';
    label.prepend(input); crt.append(label); on(input, 'change', () => change({[id]: input.checked}));
  }
  const picks = {};
  for (const [id, title] of Object.entries(colors)) {
    const label = node('label', title), input = picks[id] = node('input'); input.type = 'color';
    label.append(input); swatches.append(label);
    on(input, 'input', () => {
      const prefs = get(); prefs.colors = {...prefs.colors, [id]: input.value}; prefs.palette = 'custom';
      preview();
    });
    on(input, 'change', () => change({palette: 'custom', colors: get().colors}));
  }
  function preview() {
    const prefs = get(); root.dataset.palette = prefs.palette;
    for (const [key, [, , , , property, unit]] of Object.entries(ranges)) {
      if (property) root.style.setProperty(property, `${prefs[key]}${unit}`);
    }
    root.style.setProperty('--reading-size', `${prefs.text_size}px`);
    root.style.setProperty('--conversation-font', fonts[prefs.font]);
    for (const id of Object.keys(colors)) {
      if (prefs.palette === 'custom' && prefs.colors[id]) root.style.setProperty(`--${id}`, prefs.colors[id]);
      else root.style.removeProperty(`--${id}`);
    }
    for (const id of ['roll', 'glitch', 'fringe', 'art_filter']) root.dataset[id.replace('_', '')] = String(prefs[id]);
  }
  function render() {
    preview();
    const prefs = get(), style = getComputedStyle(root);
    palette.value = prefs.palette; family.value = prefs.font;
    for (const [key, inputs] of Object.entries(controls)) for (const input of inputs) input.value = prefs[key];
    for (const [key, input] of Object.entries(switches)) input.checked = prefs[key];
    for (const [key, input] of Object.entries(picks)) input.value = prefs.colors[key] || style.getPropertyValue(`--${key}`).trim();
  }
  signal.addEventListener('abort', () => { host.replaceChildren(); root.dataset.effects = 'off'; }, {once: true});
  return {render};
}
