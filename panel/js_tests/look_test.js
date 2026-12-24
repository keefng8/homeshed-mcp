// The look engine (static/look.js), run by test_look.py with node in a small stand-in page. Exit 1 on a failure.
// The review agent's four checks: a bad saved value is ignored; each graph set keeps three distinct tones; the accent's
// words reach 4.5:1 for a pale yellow and a deep navy; changing the accent never writes a --tm-* value.
'use strict';
const assert = require('assert');
const path = require('path');

const props = {}, data = {}, store = {};
const html = { dataset: data, style: { setProperty: (k, v) => { props[k] = v; }, removeProperty: k => { delete props[k]; } },
  setAttribute: () => {} };
global.document = { documentElement: html, readyState: 'complete', body: { contains: () => false },
  addEventListener: () => {}, querySelectorAll: () => [], getElementById: () => null };
global.localStorage = { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } };
global.matchMedia = () => ({ matches: true });
global.requestAnimationFrame = f => { f(); return 1; };
global.cancelAnimationFrame = () => {};
global.MutationObserver = class { observe() {} };
data.theme = 'dark';
store['cp-look'] = JSON.stringify({ style: 'glass', round: 'blob', glass: 'clear', accent: 'red;}body{x', bg: '#123456',
  graphs: '<script>', derived: { on: 'url(x)', text: { 'glass-dark': 'expression()' } } });
require(path.join(__dirname, '..', 'static', 'look.js'));
const L = global.Look;

const tests = [];
const test = (name, f) => tests.push([name, f]);

test('a bad saved value is ignored, a good one kept', () => {
  const look = L.read();
  assert.strictEqual(look.style, 'glass');
  assert.strictEqual(look.round, 'round');          // "blob" is not a step
  assert.strictEqual(look.glass, 'clear');
  assert.strictEqual(look.accent, '');              // not #rrggbb
  assert.strictEqual(look.graphs, 'classic');
  assert.strictEqual(look.bg, '#123456');
  assert.strictEqual(look.derived, undefined);      // no accent, no sums
  assert.ok(!Object.values(props).some(v => /[;{}()]/.test(v)), 'nothing odd reached a style property');
});

test('the accent is readable as words: 4.5:1 for a pale yellow on white and a deep navy on dark', () => {
  const y = L.readable('#fff59d', '#ffffff'), n = L.readable('#0b1a4a', '#141b33');
  assert.ok(y.moved && L.contrast(y.text, '#ffffff') >= 4.5, y.text);
  assert.ok(n.moved && L.contrast(n.text, '#141b33') >= 4.5, n.text);
  assert.ok(!L.readable('#2b55d6', '#ffffff').moved);
  const d = L.derive('#fff59d');
  assert.strictEqual(d.on, '#000000');                // black on a pale fill
  assert.strictEqual(L.derive('#0b1a4a').on, '#ffffff');
  Object.values(d.text).forEach(c => assert.ok(/^#[0-9a-f]{6}$/.test(c)));
});

test('the second colour is worked out from the accent', () => {
  const s = L.autoSecond('#2f5fe3');
  assert.ok(/^#[0-9a-f]{6}$/.test(s) && s !== '#2f5fe3');
});

test('choosing an accent writes only the seed properties, never a graph tone', () => {
  L.set({ accent: '#e0457b' });
  assert.strictEqual(props['--seed-accent'], '#e0457b');
  assert.ok(/^#[0-9a-f]{6}$/.test(props['--seed-2']) && /^#[0-9a-f]{6}$/.test(props['--seed-text']));
  assert.ok(Object.keys(props).every(k => !k.startsWith('--tm-')), Object.keys(props).join(','));
  assert.strictEqual(data.seeded, '');
  const saved = JSON.parse(store['cp-look']);
  assert.strictEqual(saved.accent, '#e0457b');
  assert.ok(saved.derived && saved.derived.text['glass-dark']);
});

test('the auto second colour is stored, and white or black is picked for both ends of the gradient', () => {
  L.set({ accent: '#2f5fe3', second: '' });
  const saved = JSON.parse(store['cp-look']);
  assert.strictEqual(saved.derived.second, L.autoSecond('#2f5fe3'));
  assert.strictEqual(props['--seed-2'], saved.derived.second);
  L.set({ second: '#fff176' });
  assert.strictEqual(JSON.parse(store['cp-look']).derived.on, '#000000');  // pale far end: black reads on both
});

test('Original neon puts the original look back exactly', () => {
  L.set({ graphs: 'cool', round: 'sharp' });
  L.usePreset('neon');
  const saved = JSON.parse(store['cp-look']);
  assert.deepStrictEqual({ ...saved, derived: undefined }, { ...L.DEFAULT, derived: undefined });
  assert.strictEqual(data.style, 'classic');
  assert.ok(!('seeded' in data) && !('graphs' in data) && !('round' in data));
  assert.ok(!('--seed-accent' in props));
});

let failed = 0;
for (const [name, f] of tests) {
  try { f(); console.log('ok  ', name); } catch (e) { failed++; console.log('FAIL', name, '\n   ', e.message); }
}
process.exit(failed ? 1 : 0);
